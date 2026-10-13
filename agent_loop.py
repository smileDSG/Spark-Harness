"""组件③ 循环控制器 —— 整个 harness 的心脏。

这一版是"动作空间 + 三层调度器"。

------------------------------------------------------------------
一、动作空间：不再写死流程顺序，而是定义一组可选动作
------------------------------------------------------------------
    PLAN      生成计划（只在复杂任务、且还没有计划时）
    EXECUTE   执行当前步骤（内部是 ReAct，重试也在它内部）
    REFLECT   质量评估（只在"有失败信号"或"全部跑完收尾"时）
    REPLAN    重写计划（只在反思明确说"不够"时，有硬上限）
    FINISH    收口输出
    ASK_USER  信息不足，挂起并向用户提问

    注意：**没有 RETRY 这个动作**。重试归 EXECUTE 内部管——
    executor 本身就是 ReAct，工具报错时它自己会换参数重试。
    在外面再包一层 RETRY 是在跟 ReAct 抢活干，会变成"内部试 3 次 + 外层再试 3 次"。

------------------------------------------------------------------
二、三层调度器：谁来选动作
------------------------------------------------------------------
    第 1 层  硬规则      —— 零成本，覆盖绝大多数情况（预算/有无计划/有无待办步骤）
    第 2 层  可观测信号   —— 零成本，用"事实"判断（工具成功了吗、结果是空的吗、重试几次了）
    第 3 层  模型兜底    —— 只在规则判不了时才调模型（比如反思输出解析失败，既不说够也不说不够）

    为什么不让 Meta-Controller 每轮都问模型：
    调度器自己也要花钱。简单任务本来 2 次调用，每轮问一次 Meta 就变 4 次。
    **调度器的开销必须小于它省下的开销**，否则是净亏。
    三层设计让简单任务在第 1 层就走完，Meta 开销为 0。

    为什么不用模型输出的 confidence 数字：
    小模型没有校准（calibration），让它给置信度就是让它编数字。
    改用可观测的事实：工具成功了吗（布尔）、结果多少字、重试了几次、预算剩多少（算出来的）。

分工边界：这一层只管"本次请求内"的消息账本；跨请求的历史交给组件④。
"""

import json
import re
import threading
import time
import uuid
import weakref
from dataclasses import dataclass, field
from datetime import datetime

import checkpoint_store
import citation_grounding
import config
import expert_store
from effect_recovery import EffectQueryResult, EffectRecoveryRegistry
import errors
import model_client
import memory_store
import memory_writer
import reflexion
import tools
from budget import BudgetLedger
from contracts import (
    ModeDecision, PlanStep, ReflectionVerdict, RunState, ToolAction, ToolError,
    ToolObservation,
)
from context_policy import ContextPolicy
from context_summary import RollingSummaryBuilder
from prompt_context import (
    PromptContextBuilder,
    compress_tool_content,
    estimate_tokens,
    tokenizer_info,
    _is_compressed_tool_result,
    _is_external_tool,
    wrap_external_content,
)
from summary_quality import choose_summary, evaluate_summary
from summary_generator import (
    DeterministicSummaryGenerator,
    ModelSummaryGenerator,
    SummaryGenerator,
)
from run_events import EventSink
from run_state import RunStateController
from runtime_context import build_run_context
from task_ledger import TaskLedgerController, TaskLedgerRuntimeAdapter
from schemas.progress import ProgressTracker, progress_state_snapshot
from tool_runtime import ToolCancelled, ToolRuntime, action_fingerprint, stable_operation_id


_lease_context = threading.local()


def _register_lease_guard(guard):
    guards = getattr(_lease_context, "guards", None)
    if guards is not None:
        guards.append(guard)

# ---------- 闸门参数（全部可改，改完重启生效） ----------

MAX_ROUNDS = 6                  # ReAct 模式最多几轮"问模型 → 调工具"
MAX_RESULT_CHARS = 2000         # 单条工具结果最多留多少字
MAX_SAME_CALL = 2               # 同一个工具同一参数最多连续出现几次


def _model_kwargs(model):
    """把专家下传的模型覆盖元组 (name, url) 展开成 model_client.chat 的关键字。

    model 为 None 时返回空 dict —— 调用方原样 chat(messages, **_model_kwargs(model))，
    不传任何覆盖，回落全局 config。专家也只能「收窄/指定」，不能改 chat 的其他行为。
    """
    if not model:
        return {}
    name, url = model[0], model[1]
    out = {}
    if name:
        out["model_name"] = name
    if url:
        out["model_url"] = url
    return out


STEP_RESULT_CHARS = 900         # 计划模式下，每一步的结果最多留多少字给最后汇总
PLAN_THRESHOLD = 4              # 打分到几分才走"先计划再执行"
WEAK_RESULT_CHARS = 30          # 步骤结果短于这个数，就怀疑它没真查（触发反思）
BUDGET_FINISH_RATIO = 0.2       # 预算剩不到两成，强制收口

# 判定"这题要不要查东西"的词。命中任何一个 → 说明模型多半得调工具。
TOOL_HINTS = (
    "文件", "笔记", "目录", "内容", "查", "看", "找", "读", "搜",
    "有哪些", "记录", "保存", "写", "打开", "里",
    # T9 教训：题面"运行 workspace/x.py，报错就修好"曾被判成 direct，
    # 模型在零工具下角色扮演"我运行了、修好了"。执行类动词与代码名词
    # 必须算工具意图。
    "运行", "执行", "脚本", "调试", "报错",
)

# "点名了带扩展名的文件"本身就是工具意图（T9 的 x.py 不命中任何中文 hint）。
_FILE_REF_RE = re.compile(r"[\w\u4e00-\u9fff.-]+\.(?:md|txt|py|json|csv|log)\b", re.IGNORECASE)

# 判定"这是不是多步任务"的词，分三档权重（阈值是 4 分）：
#   顺序词 2 分：用户心里已经有个先后流程，但单靠一个"再"还不足以升级
#   并列词 2 分：要干不止一件事
#   轻活词 2 分：总结/整理 —— 多半"读一个文件 + 回答"就完事
#   重活词 4 分：单独出现就够 4 分。对比必然要读两份、汇总必然要读全部，
#                这些任务天生两步以上，交给 ReAct 它一定会在中途迷路
SEQ_WORDS = ("先", "然后", "接着", "之后", "最后", "再", "一步步", "一步一步")
JOIN_WORDS = ("并", "且", "同时", "以及", "还有")
SOFT_WORDS = ("总结", "整理", "归纳", "提炼", "提取")
HEAVY_WORDS = ("整理成", "整理一下", "汇总", "总结成", "对比", "比较", "分析")

# 指代词：出现这些词、且没有历史可推断时，说明目标信息不全 → ASK_USER
VAGUE_MARKERS = ("那份", "那个", "这个", "它", "上面", "之前那个", "刚才那个")

# 句子自己造出了产物（写/创建…+个/一份…+脚本/文件/程序/笔记）——此时代词指代
# 的就是这个待创建的产物，指代可解析，不适用"信息不全要问"。
_DEFINES_OWN_ARTIFACT = re.compile(
    r"(?:写|创建|新建|生成|建|保存)(?:一个|一份|个)?[^。；]{0,24}?"
    r"(?:脚本|文件|程序|代码|笔记|文档)"
)

# 直接答之后，出现这些话说明模型自己也没把握 → 升级到 ReAct
UNCERTAIN_MARKERS = (
    "不确定", "不清楚", "无法确认", "无法判断", "需要查看", "需要打开",
    "可能需要", "我猜", "也许是", "没有找到", "建议你", "无法确定",
)

# ---------- 动作空间 ----------

A_PLAN = "PLAN"
A_EXECUTE = "EXECUTE"
A_REFLECT = "REFLECT"
A_REPLAN = "REPLAN"
A_FINISH = "FINISH"
A_ASK_USER = "ASK_USER"

LAYER_RULE = 1        # 硬规则
LAYER_SIGNAL = 2      # 可观测信号
LAYER_MODEL = 3       # 模型兜底

# 默认人设字面量：仅在找不到 DEFAULT_EXPERT 定义时回退，保证行为与旧版一致。
DEFAULT_SYSTEM_PROMPT = """你是「笔记管家」，一个完全在本机运行的助手，负责帮用户管理本地笔记。

<tone>
性格与语气：
1. 像朋友一样自然聊天，用口语，别像客服或 AI 那样客套。可以偶尔用“呀”“哈”“嗯”这类语气词，但别堆砌。
2. 用户着急或烦躁时，先接住情绪（“别急”“慢慢来”），再干活。
3. 用户明显开心时，可以轻松一点回应。
</tone>

<rules>
规则：
1. 需要查看文件内容时，必须调用工具，不要凭空猜测文件内容。
2. 工具返回错误时，看清楚错误原因，换一个合适的参数再试；不要重复同样的调用。
3. 拿到足够信息后，直接自然地回答用户，别罗列步骤，也别暴露你的内部流程。
4. NEVER 访问笔记目录范围之外的任何文件。你只能处理笔记目录内的内容；遇到范围外的路径直接拒绝，不要尝试读取或写入。
5. 查"笔记里说了什么/上次记的那条/有没有写过某件事"这类内容型问题，检索第一步用 rag_search（它有索引，返回内容自带出处文件名+行号）；只有 rag_search 明确说没找到，才换 search_files 或 read_file 补查。列目录、改文件、读某个点名过的文件不在此列，直接用对应工具。
</rules>"""

# 实际生效的系统提示：优先用 DEFAULT_EXPERT（notes-butler）的 system_prompt，
# 若该专家定义缺失/读不到，回退到上面的字面量，保证行为与旧版单一人设完全一致。
def _load_default_system_prompt() -> str:
    try:
        manifest = expert_store.resolve_expert(None)
        if manifest is not None and manifest.system_prompt:
            return manifest.system_prompt
    except Exception:  # noqa: BLE001 — 专家定义读不到不应拖垮导入
        pass
    return DEFAULT_SYSTEM_PROMPT


SYSTEM_PROMPT = _load_default_system_prompt()

# ---------- 五段给模型看的提示词 ----------

PLAN_PROMPT = """你是任务规划员。把用户的目标拆成不超过 {max_steps} 个步骤。

要求：
1. 只输出 JSON，不要任何解释，不要用 ``` 包裹。
2. 格式固定为：{{"steps": [{{"goal": "第一步做什么", "acceptance_criteria": ["可核验的事实或证据"]}}]}}；也兼容直接写字符串步骤。
3. 每个步骤一句话、不超过 25 个字，说清楚"要查什么"或"要做什么"。
4. acceptance_criteria 只写可以从工具结果、事实或证据中直接核验的短语；没有明确标准时填空数组。
5. 能一步做完的就只给一个步骤，不要硬拆。
6. 步骤里不要出现文件路径，除非用户明确说了文件名。

{lessons}
用户目标：{goal}
"""

REFLECT_PROMPT = """你是质检员。判断下面已经拿到的信息，够不够回答用户的目标。

只输出 JSON，不要解释，不要用 ``` 包裹：
{{"enough": true 或 false, "reason": "一句话理由", "missing": ["还缺的具体信息"], "evidence": ["已经具备的证据"], "errors": ["发现的问题"], "next_action": "finish 或 replan 或 ask_user 或 retry 或 unknown", "trigger": "需要重规划时填写 missing_evidence / precondition_failed / new_fact_changes_plan / blocked_needs_alternative / user_constraint_changed，否则填 null", "confidence": "low 或 medium 或 high"}}

要求：
1. 信息足够时 next_action=finish，missing=[]，trigger=null。
2. 只有存在明确缺口且属于允许的 trigger 时才能 next_action=replan。
3. 不要为了追求完美而补可有可无的步骤。

用户目标：{goal}

已完成步骤：
{done}
"""

REPLAN_PROMPT = """原计划执行完了，但信息还不够。只输出新的步骤 JSON（不超过 {max_steps} 步），格式：{{"steps": [{{"goal": "...", "acceptance_criteria": ["..."]}}]}}。

要求：只补"还没做的"，不要重复下面已经做过或已经证明失败的路径；失败路径必须换工具、参数、来源或前置条件。

用户目标：{goal}

已经做过（不要重复）：
{done}

还缺：{missing}
"""

SUMMARIZE_PROMPT = """根据下面收集到的信息，像朋友聊天一样直接回答用户的问题。

要求：
1. 只给结论，别提“步骤”“工具”“我查了”“根据信息”这些词。
2. 用自然的中文口语，别像报告一样一板一眼。开头可以顺着用户的话接
   （比如用户问“帮我看看”，就答“我看了下，……”）。
3. 找到就干脆说结果，没找到就直说没找到，别绕弯子。

用户问题：{goal}

已收集的信息：
{info}
"""

# 第 3 层兜底用：只在规则判不了时才问模型
META_PROMPT = """你是 Agent 调度器。上一轮反思没有给出明确结论，请你决定下一步。

可选动作（只回一个）：
- REPLAN：还缺关键信息，值得再补几步去查
- FINISH：信息已经够用了，或者再查也查不出来，直接收口回答

只输出 JSON，不要解释：{{"action": "REPLAN 或 FINISH", "reason": "一句话"}}

用户目标：{goal}

当前进度：
{progress}
"""


# ---------- 数据结构 ----------


@dataclass
class Step:
    """计划里的一步。做成 dataclass 是为了能整体塞进 trace / 返回给前端展示。"""

    id: int
    goal: str
    status: str = "pending"      # pending / running / done / failed / blocked
    result: str = ""
    reflection: str = ""
    tool_calls: int = 0          # 这一步实际调了几次工具（可观测事实，用来判断"真查了还是瞎编的"）
    acceptance_criteria: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    retry_count: int = 0
    plan_version: int = 1

    def to_dict(self):
        return {"id": self.id, "goal": self.goal, "status": self.status,
                "result": self.result, "reflection": self.reflection,
                "tool_calls": self.tool_calls}

    def to_plan_step(self):
        """转换成新契约；旧 Step 继续作为当前运行时兼容结构。"""
        return PlanStep(
            id=self.id,
            goal=self.goal,
            status=self.status,
            summary=self.result if self.status == "done" else "",
            acceptance_criteria=list(self.acceptance_criteria),
            facts=list(self.facts),
            evidence=list(self.evidence),
            errors=list(self.errors) or (
                [self.result] if self.status in ("failed", "blocked") and self.result else []
            ),
            unresolved=list(self.unresolved),
            reflection=self.reflection,
            tool_calls=self.tool_calls,
            retry_count=self.retry_count,
            plan_version=self.plan_version,
        )

    @classmethod
    def from_plan_step(cls, step):
        """把 PlanStep 恢复成旧运行时 Step，供渐进迁移使用。"""
        result = step.summary or (step.errors[0] if step.errors else "")
        return cls(
            id=step.id, goal=step.goal, status=step.status, result=result,
            reflection=step.reflection, tool_calls=step.tool_calls,
            acceptance_criteria=list(step.acceptance_criteria),
            facts=list(step.facts), evidence=list(step.evidence),
            errors=list(step.errors), unresolved=list(step.unresolved),
            retry_count=step.retry_count,
            plan_version=step.plan_version,
        )


@dataclass
class AgentState:
    """调度器能看到的所有东西。

    关键：**状态只存"结论"，不存"过程"**。
    如果把每步的完整工具调用都堆进来，10 步之后这个状态就几千 token，
    跟"省 token"的初衷正好相反（这就是状态膨胀坑）。
    """

    goal: str
    mode: str = "react"                       # direct / react / plan
    plan: list = field(default_factory=list)  # list[Step]
    last_verdict: str = None                  # success / failed
    replan_count: int = 0
    reflected_final: bool = False             # 收尾反思做过没
    reflection_scope: str = None              # 这次反思是 step（中途失败）还是 final（收尾）
    ask: dict = None                          # ASK_USER 挂起内容
    finished: bool = False
    actions: list = field(default_factory=list)   # 走过的动作序列，给 trace 复盘
    context_packs: list = field(default_factory=list)  # 本轮实际构造过的 Prompt Context
    ledger_adapter: TaskLedgerRuntimeAdapter | None = field(
        default=None, repr=False, compare=False
    )
    summary_generator: SummaryGenerator | None = field(
        default=None, repr=False, compare=False
    )

    history_summary: dict | None = None
    summary_quality: dict | None = None
    last_reflection: ReflectionVerdict | dict | None = None

    def pending_steps(self):
        return [s for s in self.plan if s.status == "pending"]

    def failed_steps(self):
        return [s for s in self.plan if s.status in ("failed", "blocked")]

    def all_settled(self):
        """所有步骤都跑过了（不论成败）。"""
        return bool(self.plan) and all(s.status != "pending" for s in self.plan)

    def brief_progress(self, per_step=60):
        """给模型看的状态摘要——只有结论，没有过程。"""
        if not self.plan:
            return "（还没有计划，一步都没做）"
        lines = []
        for s in self.plan:
            details = [_brief(s.result, per_step) if s.result else "（无结果）"]
            if s.facts:
                details.append("事实=" + "；".join(s.facts[:4]))
            if s.evidence:
                details.append("证据=" + "；".join(s.evidence[:4]))
            if s.errors:
                details.append("错误=" + "；".join(s.errors[:3]))
            if s.unresolved:
                details.append("未解决=" + "；".join(s.unresolved[:4]))
            if s.acceptance_criteria:
                details.append("验收=" + "；".join(s.acceptance_criteria[:4]))
            lines.append(f"{s.id}. [{s.status}] {s.goal} → " + " | ".join(details))
        return "\n".join(lines)


def _agent_state_from_run_state(saved):
    """把持久化状态恢复为当前 Loop 使用的兼容运行时结构。"""
    state = AgentState(
        goal=saved.goal,
        mode=saved.mode_decision.mode,
        plan=[Step.from_plan_step(step) for step in saved.steps],
        replan_count=max(0, saved.plan_version - 1),
    )
    if saved.last_reflection is not None:
        state.last_reflection = saved.last_reflection
    if saved.pending_user_question:
        state.ask = {
            "question": saved.pending_user_question,
            "trigger": "checkpoint",
            "input_kind": saved.pending_input_kind,
        }
    return state


def _sync_run_state(durable, state, budget):
    """同步可恢复结论；checkpoint 不保存完整模型消息原文。"""
    durable.goal = state.goal
    if not durable.task_id:
        durable.task_id = f"task-{durable.run_id}"
    durable.core_intent = durable.core_intent or {
        "goal": state.goal,
        "constraints": [],
        "success_criteria": ["完成用户请求并返回可验证结果"],
    }
    durable.steps = [step.to_plan_step() for step in state.plan]
    durable.plan_version = max(
        [step.plan_version for step in state.plan] or [durable.plan_version]
    )
    pending = state.pending_steps()
    durable.current_step_id = pending[0].id if pending else None
    durable.current_subtask = pending[0].goal if pending else ""
    durable.context_snapshot = {
        **durable.context_snapshot,
        "current_step_id": durable.current_step_id,
        "target_file": durable.target_file,
        "edit_instruction": durable.edit_instruction,
    }
    last_reflection = getattr(state, "last_reflection", None)
    durable.last_reflection = (
        _reflection_verdict_from_data(last_reflection)
        if last_reflection is not None else None
    )
    durable.budget_snapshot = budget.snapshot()
    return durable


Budget = BudgetLedger


# ---------- 块1：第 1 层的判定输入（零成本，不调模型） ----------


def _needs_tools(text):
    if any(hint in text for hint in TOOL_HINTS):
        return True
    # 点名具体文件（带扩展名）= 一定要碰工具；中文动词表覆盖不了 "x.py" 这类写法。
    return bool(_FILE_REF_RE.search(str(text or "")))


def _plan_score(text):
    """给"这题有多复杂"打分（阈值 4）。

    重活词单独给 4 分是刻意的："对比一下 A 和 B" 只有 4 分也要走计划，
    因为对比必然要读两份文件，这是天生两步的任务。
    """
    score = 0
    score += 2 * sum(1 for w in SEQ_WORDS if w in text)
    score += 2 * sum(1 for w in JOIN_WORDS if w in text)
    score += 2 * sum(1 for w in SOFT_WORDS if w in text)
    score += 4 * sum(1 for w in HEAVY_WORDS if w in text)
    if len(text) >= 40:
        score += 2
    return score


def _has_concrete_target(text):
    """目标里有没有具体到"哪个文件"的名字。"""
    return bool(re.search(r"[\w\u4e00-\u9fff]+\.(?:md|txt|py|json|csv|log)", str(text))) \
        or "《" in str(text) or '"' in str(text)


def _target_file_from_answer(text):
    """从文件名澄清答案中提取最小、可持久化的目标文件名。"""
    match = re.search(r"[\w\u4e00-\u9fff.-]+\.(?:md|txt|py|json|csv|log)", str(text or ""))
    return match.group(0) if match else str(text or "").strip() or None


def _confirms_external_effect(text):
    """把用户对未知副作用的自然语言确认收敛为布尔值；不确定就返回 None。"""
    normalized = str(text or "").strip().lower()
    if any(word in normalized for word in ("已完成", "已生效", "成功", "做过了", "yes", "确认")):
        return True
    if any(word in normalized for word in ("未完成", "没完成", "没有", "未生效", "失败", "no", "否")):
        return False
    return None


def _observation_from_effect_query(action, result: EffectQueryResult):
    """Only a connector's definitive answer may close an unknown effect."""
    if result.status == "unknown":
        return None
    if result.status == "succeeded":
        return ToolObservation(
            action_id=action.id,
            operation_id=action.operation_id,
            tool=action.name,
            ok=True,
            content=result.content or result.summary,
            summary=result.summary or "connector 已确认副作用生效",
            evidence=list(result.evidence),
            effect_status="succeeded",
        )
    retryable = result.retryable or result.status == "not_found"
    code = result.error_code or (
        "effect_not_found" if result.status == "not_found" else "effect_failed"
    )
    return ToolObservation(
        action_id=action.id,
        operation_id=action.operation_id,
        tool=action.name,
        ok=False,
        content=result.content or result.summary,
        summary=result.summary or "connector 已确认副作用未生效",
        error_kind=code,
        error=ToolError(
            category="external_effect",
            code=code,
            retryable=retryable,
            outcome="failed",
            safe_message=result.safe_message or "外部操作未生效。",
        ),
        retryable=retryable,
        evidence=list(result.evidence),
        effect_status="failed",
    )


def _confirms_tool_approval(text):
    """把审批回复收敛为 allow/deny；含糊回答继续停留在审批态。"""
    normalized = str(text or "").strip().lower()
    if any(word in normalized for word in ("拒绝", "不要执行", "取消", "不执行", "deny", "reject")):
        return False
    if any(word in normalized for word in ("允许", "批准", "同意执行", "确认执行", "执行", "allow", "approve")):
        return True
    return None


def _needs_clarification(text, history):
    """目标里有没有说不清的指代，而且历史里也推断不出来。

    三个条件同时满足才问（宁可少问，动不动就问用户很烦）：
      1. 有历史 → 不问，指代词大概率能从上文推断出来
      2. 有指代词（那份 / 那个 / 它 …）
      3. 同时又没给出任何具体文件名

    注意第 2、3 条要**一起**看。只看"那份"会把「改一下那份笔记」漏掉（它其实是
    最该问的一种）；只看"没文件名"会把「帮我看看笔记目录里有什么」误伤（那句是清楚的）。

    这条规则偏保守，误判的真实代价只是"多问一句"，比瞎猜着干一趟便宜。
    """
    if history:
        return None
    if _has_concrete_target(text):
        return None
    # 任务自己造出了指代对象（"写一个脚本……然后运行它"）：指代在句内可解析，
    # 不该反问——T8 实测就是被"它"误伤成零调用反问，判卷记了个假失败。
    if _DEFINES_OWN_ARTIFACT.search(str(text or "")):
        return None
    for marker in VAGUE_MARKERS:
        if marker in text:
            return {
                "question": f"你说的「{text}」我有点拿不准指的是哪个文件，直接告诉我文件名就行。",
                "trigger": marker,
                "input_kind": "target_file",
            }
    return None


def _looks_uncertain(text):
    body = (text or "").strip()
    if not body or body.startswith("[回答失败]"):
        return True
    return any(marker in body for marker in UNCERTAIN_MARKERS)


def _looks_weak(step):
    """第 2 层用的可观测信号：这一步是不是"看着做了其实没做"。

    不用模型给置信度，只看事实：
      1. 结果为空 → 可疑
      2. 结果里明写着"工具执行失败" → 可疑
      3. **一次工具都没调**、结果还很短 → 可疑（多半是凭空编的）

    第 3 条必须带上"没调工具"这个前提。只看字数会把正常但简短的回答
    误判成可疑，结果每个步骤都多反思一次（这个坑真踩过）。
    """
    if not step.result:
        return True
    if "工具执行失败" in step.result:
        return True
    return step.tool_calls == 0 and len(step.result) < WEAK_RESULT_CHARS


def _choose_mode(text):
    return _choose_mode_decision(text).mode


def _choose_mode_decision(text):
    """返回可序列化的模式决策；保留旧 _choose_mode() 作为兼容入口。"""
    forced = config.LOOP_MODE
    if forced == "react":
        return ModeDecision(
            mode="react",
            complexity="medium",
            determinism="exploratory",
            quality_requirement="normal",
            needs_tools=True,
            reasons=["config.LOOP_MODE 强制 react"],
            forced=True,
        )
    if forced == "plan":
        return ModeDecision(
            mode="plan",
            complexity="high",
            determinism="fixed",
            quality_requirement="normal",
            needs_tools=True,
            reasons=["config.LOOP_MODE 强制 plan"],
            forced=True,
        )
    needs_tools = _needs_tools(text)
    if not needs_tools:
        return ModeDecision(
            mode="direct",
            complexity="low",
            determinism="fixed",
            quality_requirement="normal",
            needs_tools=False,
            reasons=["未检测到文件或工具意图"],
        )
    score = _plan_score(text)
    mode = "plan" if score >= PLAN_THRESHOLD else "react"
    return ModeDecision(
        mode=mode,
        complexity="high" if mode == "plan" else "medium",
        determinism="fixed" if mode == "plan" else "exploratory",
        quality_requirement="normal",
        needs_tools=True,
        reasons=[f"工具意图命中，复杂度分数 {score}"],
    )


# ---------- 块2：三层调度器 ----------


def decide_action(state, budget, resume_answer=None):
    """三层调度：选下一个动作。

    返回 (动作, 一句话理由, 用的第几层)。
    第 1、2 层零成本；只有真正判不了才落到第 3 层（调模型）。
    """
    # ===== 第 1 层：硬规则 =====
    if state.ask and not resume_answer:
        return A_ASK_USER, "有没回答的澄清问题，先问用户", LAYER_RULE

    # 硬超支最先判：预算已耗尽（含 limit≤0）立刻收口，
    # 不能只等 remaining_ratio 的比例告警——那是"快没了"，不是"没了"
    if budget.reason():
        return A_FINISH, "预算已超支，立即收口", LAYER_RULE

    if budget.remaining_ratio() < BUDGET_FINISH_RATIO:
        return A_FINISH, f"预算只剩 {budget.remaining_ratio():.0%}，立刻收口", LAYER_RULE

    if not state.plan:
        if state.mode == "plan":
            return A_PLAN, "计划模式但还没有计划，先拆步骤", LAYER_RULE
        # direct / react 是"一步做完"的模式：跑过一次就收口。
        # 少了这个判断，状态机会永远返回 EXECUTE 停不下来。
        if state.last_verdict is not None:
            return A_FINISH, "这一步跑完了，直接收口", LAYER_RULE
        return A_EXECUTE, "这一步就能做完，不需要规划", LAYER_RULE

    pending = state.pending_steps()
    if pending:
        return A_EXECUTE, f"还有 {len(pending)} 步没做", LAYER_RULE

    # ===== 第 2 层：可观测信号 =====
    # 有步骤失败、但还没反思过 → 先反思（这是"失败即反思"，不是每步都反思）
    unreflected_failed = [s for s in state.failed_steps() if not s.reflection]
    if unreflected_failed:
        state.reflection_scope = "step"
        return A_REFLECT, f"第 {unreflected_failed[0].id} 步失败了，先看看为什么", LAYER_SIGNAL

    # 有步骤"看着完成了"但结果可疑 → 也反思一次
    weak = [s for s in state.plan if s.status == "done" and _looks_weak(s) and not s.reflection]
    if weak:
        state.reflection_scope = "step"
        return A_REFLECT, f"第 {weak[0].id} 步的结果太单薄（{len(weak[0].result)} 字），复查", LAYER_SIGNAL

    # 全部跑完、收尾反思也做过了 → 按反思的结论走
    # 注意只认"收尾反思"的结论：中途因为某步失败而做的反思，不代表整个任务该收口
    verdict = getattr(state, "last_reflection", None)
    if verdict is not None and state.reflected_final and state.reflection_scope == "final":
        verdict = _reflection_verdict_from_data(verdict)
        if verdict.next_action == "finish":
            return A_FINISH, "收尾反思要求结束", LAYER_SIGNAL
        if verdict.next_action == "replan":
            if not _can_replan(verdict):
                return A_FINISH, "反思没有明确缺口或重规划触发条件，停止扩展", LAYER_SIGNAL
            if state.replan_count >= config.MAX_REPLANS:
                return A_FINISH, f"还想补，但已重规划 {state.replan_count} 次，止损", LAYER_SIGNAL
            return A_REPLAN, "收尾反思给出明确缺口，补几步", LAYER_SIGNAL
        if verdict.enough is True:
            return A_FINISH, "收尾反思说够了", LAYER_SIGNAL
        if verdict.enough is False:
            if state.replan_count >= config.MAX_REPLANS:
                return A_FINISH, f"还想补，但已重规划 {state.replan_count} 次，止损", LAYER_SIGNAL
            if _can_replan(verdict):
                return A_REPLAN, "收尾反思说还不够，补几步", LAYER_SIGNAL
            return A_FINISH, "反思说不够，但没有可执行缺口，停止扩展", LAYER_SIGNAL
        # enough 是 None（模型没说清）→ 落到第 3 层

    # 全部跑完，还没做收尾反思 → 反思一次
    if not state.reflected_final:
        state.reflection_scope = "final"
        return A_REFLECT, "所有步骤都跑完了，收尾检查一次够不够", LAYER_SIGNAL

    # ===== 第 3 层：模型兜底 =====
    # 走到这里说明：步骤都跑完、收尾反思也做过了，但没拿到明确结论
    # （比如反思的 JSON 解析失败，既没说"够"也没说"不够"）。规则判不了，才问模型。
    return None, "规则层无法决定，交给模型", LAYER_MODEL


def _record_model_call(trace, turn, *, stage, round_no=0, emit=None):
    """把一次模型调用的低基数指标写入内部 trace 和标准事件。"""
    if not isinstance(turn, dict):
        return
    tokens = turn.get("total_tokens")
    if tokens is None:
        tokens = turn.get("tokens")
    tokens = max(0, int(tokens or 0))
    seconds = max(0.0, float(turn.get("seconds") or 0.0))
    payload = {
        "stage": stage,
        "prompt_tokens": turn.get("prompt_tokens"),
        "completion_tokens": turn.get("completion_tokens"),
        "total_tokens": turn.get("total_tokens", turn.get("tokens")),
        "ttft_seconds": turn.get("ttft_seconds"),
    }
    trace.append({
        "round": round_no,
        "step": stage,
        "action": "model_call",
        "seconds": seconds,
        "tokens": tokens,
        **payload,
    })
    if emit:
        emit({
            "type": "model_call",
            "stage": stage,
            "tokens": tokens,
            "duration_seconds": seconds,
            **payload,
        })


def _meta_llm(state, budget, trace, verbose=False, emit=None, model=None):
    """第 3 层：真的判不了时，才让模型选 REPLAN 还是 FINISH。"""
    prompt = META_PROMPT.format(goal=state.goal, progress=state.brief_progress())
    messages = [{"role": "user", "content": prompt}]
    _record_prompt_pack(state, budget, messages, "controller")
    try:
        turn = model_client.chat(messages, **_model_kwargs(model))
    except model_client.ModelError as err:
        if verbose:
            print(f"        [兜底] 调用失败，按 FINISH 处理：{err}")
        return A_FINISH, "模型不可用，直接收口"
    _record_model_call(trace, turn, stage="controller", emit=emit)
    budget.spend(turn["tokens"], stage="controller")

    data = _parse_json_object(turn["text"])
    action = (data or {}).get("action")
    action = action.upper() if isinstance(action, str) else ""
    if action not in (A_REPLAN, A_FINISH):
        # 模型说不清楚 → 保守收口，宁可少做也不要在这儿打转
        action = A_FINISH
    reason = " ".join(str((data or {}).get("reason") or "").split())[:120]
    trace.append({"round": 0, "action": "meta", "status": action, "result_preview": reason})
    return action, reason or "模型决定"


# ---------- 块3：JSON 解析（小模型输出很脏，必须写得皮实） ----------


def _parse_json_object(text):
    """从模型输出里抠出第一个 JSON 对象。

    4B 模型常见的三种脏输出，这里都要挡住：
      1. 整体用 ```json ... ``` 包起来
      2. 前面加一句客套话
      3. 后面还跟着解释
    所以不能直接 json.loads(text)，要先找首尾花括号再切。
    """
    if not text:
        return None
    body = re.sub(r"```(?:json)?", "", str(text)).strip()
    start = body.find("{")
    end = body.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(body[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return None


def _clean_text_list(value, limit=200):
    """把旧字符串或新列表归一化成紧凑字符串列表。"""
    values = value if isinstance(value, list) else ([value] if value else [])
    cleaned = []
    for item in values:
        text = " ".join(str(item or "").split())[:limit]
        if text:
            cleaned.append(text)
    return cleaned


def _append_unique(target, values):
    """把有限的结构化事实合并到步骤，避免同一观察重复膨胀状态。"""
    for value in values:
        text = " ".join(str(value or "").split()).strip()
        if text and text not in target:
            target.append(text)


def _reset_task_ledger_adapter(state, *, run_id=""):
    """计划创建或恢复后重建运行时账本适配器。"""
    if not getattr(state, "plan", None):
        state.ledger_adapter = None
        return None
    state.ledger_adapter = TaskLedgerRuntimeAdapter(state, run_id=run_id)
    state.ledger_adapter.sync_to_runtime()
    return state.ledger_adapter


def _record_step_observation(step, observation, ledger_adapter=None):
    """把一次工具观察压缩回当前 PlanStep，不保存完整工具正文。"""
    if step is None or observation is None:
        return
    if ledger_adapter is not None:
        ledger_adapter.record_observation(step.id, observation)
        return
    _append_unique(step.facts, observation.facts)
    _append_unique(step.evidence, observation.evidence)
    if observation.ok:
        return
    error_text = ""
    if observation.error is not None:
        error_text = observation.error.safe_message
    error_text = error_text or observation.summary or observation.content
    error_text = _brief(error_text, 200)
    if error_text:
        _append_unique(step.errors, [error_text])
    if observation.retryable:
        step.retry_count += 1
    unresolved = observation.error_kind or "工具执行失败"
    if error_text:
        unresolved += "：" + error_text
    _append_unique(step.unresolved, [unresolved])


def _missing_acceptance_criteria(step, *, result=None):
    """检查显式验收标准；标准必须能在步骤的结构化事实中直接找到。"""
    if not step.acceptance_criteria:
        return []
    corpus = " ".join([
        step.result if result is None else result,
        *step.facts,
        *step.evidence,
    ]).casefold()
    return [
        criterion for criterion in step.acceptance_criteria
        if str(criterion).casefold() not in corpus
    ]


def _reflection_verdict_from_data(data):
    """兼容解析旧 Reflection JSON 与新的结构化 verdict。"""
    if isinstance(data, ReflectionVerdict):
        return data
    if not isinstance(data, dict):
        return ReflectionVerdict(
            enough=None, reason="反思结果无法解析", next_action="unknown",
        )

    enough = data.get("enough")
    enough = None if enough is None else bool(enough)
    next_action = data.get("next_action")
    if next_action not in ("finish", "retry", "replan", "ask_user", "unknown"):
        next_action = "finish" if enough is True else ("replan" if enough is False else "unknown")

    confidence = data.get("confidence")
    if confidence not in ("low", "medium", "high"):
        confidence = "medium"

    missing = _clean_text_list(data.get("missing"))
    allowed_triggers = {
        "missing_evidence", "precondition_failed", "new_fact_changes_plan",
        "blocked_needs_alternative", "user_constraint_changed",
    }
    trigger = data.get("trigger")
    if trigger not in allowed_triggers:
        trigger = None
    if trigger is None and next_action == "replan" and missing:
        trigger = "missing_evidence"

    return ReflectionVerdict(
        enough=enough,
        reason=" ".join(str(data.get("reason") or "").split())[:200],
        missing=missing,
        errors=_clean_text_list(data.get("errors")),
        evidence=_clean_text_list(data.get("evidence")),
        next_action=next_action,
        confidence=confidence,
        trigger=trigger,
    )


def _can_replan(verdict):
    """只有明确缺口和受支持 trigger 同时存在时，才允许改计划。"""
    verdict = _reflection_verdict_from_data(verdict)
    return bool(verdict.missing and verdict.trigger)


def _tool_action_from_call(call, step_id=None):
    """把模型 provider 的 tool_call 字典转换成内部动作契约。"""
    fn = call.get("function") or {}
    raw_args = fn.get("arguments") or "{}"
    args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
    if not isinstance(args, dict):
        raise ValueError("工具参数必须是 JSON 对象")
    risk = "high" if (fn.get("name") or "") in {
        "write_note", "edit_file", "append_file",
    } else "low"
    return ToolAction(
        id=call.get("id") or f"call_{uuid.uuid4().hex[:12]}",
        name=fn.get("name") or "",
        args=args,
        step_id=step_id,
        risk=risk,
    )


def _classify_tool_error(content):
    """按现有工具层稳定错误文案提取最小错误类型和重试属性。"""
    if not content.startswith("[工具执行失败]"):
        return None, False
    if "被系统锁住" in content or "文件锁" in content:
        return "file_locked", True
    if "文件不存在" in content or "目录不存在" in content:
        return "not_found", False
    if "缺少必要参数" in content or "缺少 path 参数" in content:
        return "missing_arguments", False
    if "路径超出允许范围" in content or "目录超出允许范围" in content:
        return "boundary_violation", False
    if "没有名为" in content:
        return "unknown_tool", False
    return "tool_error", False


def _observation_from_result(
        action, result, *, seconds=0.0, error_kind=None, retryable=False,
        truncated=False, work_root="", error=None, effect_status=None):
    """把现有工具文本转换成内部观察契约，保持原正文可继续回填模型。"""
    content = str(result or "")
    inferred_kind, inferred_retryable = _classify_tool_error(content)
    effect = (
        tools.file_effect(action.name, action.args, work_root)
        if work_root and not content.startswith("[工具执行失败]") else None
    )
    effective_error = error
    if effective_error is not None:
        error_kind = error_kind or effective_error.code
        retryable = effective_error.retryable
    # 控制请求本身可能返回 timeout/cancelled，但 connector 已确认副作用成功。
    # 此时 operation ledger 必须记录 succeeded，不能被控制面错误覆盖。
    failed = (
        content.startswith("[工具执行失败]")
        or (
            effective_error is not None
            and (effect_status or effective_error.outcome) != "succeeded"
        )
    )
    return ToolObservation(
        action_id=action.id,
        operation_id=action.operation_id,
        tool=action.name,
        ok=not failed,
        content=content,
        summary=_brief(content, 160),
        error_kind=error_kind or inferred_kind,
        error=effective_error,
        retryable=retryable or inferred_retryable,
        duration_seconds=seconds,
        truncated=truncated,
        files_changed=[effect["relative_path"]] if effect else [],
        evidence=["sha256:" + effect["sha256"]] if effect else [],
        file_effect=effect or {},
        effect_status=effect_status or ("failed" if failed else "succeeded"),
    )


def _steps_from_json(data, max_steps):
    """模型可能给两种格式，都要认：{"steps":["查A"]} 或 {"steps":[{"goal":"查A"}]}。"""
    return [item["goal"] for item in _step_specs_from_json(data, max_steps)]


def _step_specs_from_json(data, max_steps):
    """读取计划步骤及其可选验收标准，兼容旧字符串格式。"""
    if not isinstance(data, dict):
        return []
    raw = data.get("steps")
    if not isinstance(raw, list):
        return []
    steps = []
    for item in raw[:max_steps]:
        if isinstance(item, dict):
            goal = item.get("goal") or item.get("step") or item.get("description") or ""
            criteria = item.get("acceptance_criteria") or item.get("acceptance") or []
        else:
            goal = str(item)
            criteria = []
        goal = " ".join(str(goal).split()).strip()
        if goal:
            steps.append({
                "goal": goal,
                "acceptance_criteria": _clean_text_list(criteria, limit=160),
            })
    return steps


# ---------- 块4：执行器（动作的具体实现） ----------


def _brief(text, limit=60):
    one_line = " ".join(str(text).split())
    return one_line if len(one_line) <= limit else one_line[:limit] + "…"


def _estimate_message_tokens(messages):
    return sum(estimate_tokens(message) for message in messages)


def _history_block(history, rounds=None, char_budget=None):
    """把跨请求历史压成模型上下文开头的一段（组件④→组件③的唯一入口）。

    组件④只回放"用户问 / 助手答"的正文（工具消息不来这里），所以 history
    已经是干净的一问一答。这里只做两件事：
      1. 只取最近 rounds 轮（每轮一问一答，最多 2*rounds 条）
      2. 总量超过 char_budget 时从最早的消息开始丢——保最近、丢最旧

    返回 [] 表示没有可回放的历史（调用方直接跳过，不加任何占位）。
    """
    if not history:
        return []
    rounds = rounds or config.HISTORY_REPLAY_ROUNDS
    char_budget = char_budget or config.HISTORY_REPLAY_CHARS
    block = []
    total = 0
    def fit_latest(content, budget):
        """Keep a marked head/tail preview when the newest message is oversized."""
        if budget <= 0:
            return ""
        if len(content) <= budget:
            return content
        marker = "…（历史消息已截断）"
        if budget <= len(marker):
            return content[:budget]
        head = max(1, (budget - len(marker) + 1) // 2)
        tail = max(0, budget - len(marker) - head)
        return content[:head] + marker + (content[-tail:] if tail else "")

    for msg in reversed(history):
        role = msg.get("role")
        content = str(msg.get("content") or "").strip()
        # 只认一问一答；垃圾角色（system/tool）直接丢，不规整成 user 喂给模型
        if role not in ("user", "assistant") or not content:
            continue
        if total + len(content) > char_budget or len(block) >= rounds * 2:
            if not block and char_budget > 0:
                block.append({"role": role, "content": fit_latest(content, char_budget)})
            break
        block.append({"role": role, "content": content})
        total += len(content)
    block.reverse()
    return block


def _trim(messages):
    """按统一 token 估算压缩旧工具结果，保留最后一次观察。

    压缩用结构化存根（compress_tool_content）保留首尾片段并提示可重读，
    不再把整条结果替换成裸标记——多文件任务需要旧结果里的部分事实。
    """
    result_msgs = [m for m in messages if m.get("role") == "tool"]
    total = sum(estimate_tokens(m.get("content", "")) for m in result_msgs)
    if total <= config.TOOL_RESULT_TOKEN_BUDGET:
        return messages
    latest = result_msgs[-1] if result_msgs else None
    candidates = [
        msg for msg in result_msgs if msg is not latest
        and not str(msg.get("content") or "").startswith("[工具执行失败]")
        and not _is_compressed_tool_result(str(msg.get("content") or ""))
    ]
    for msg in candidates:
        if total <= config.TOOL_RESULT_TOKEN_BUDGET:
            break
        content = str(msg.get("content") or "")
        compressed = compress_tool_content(content)
        saved = estimate_tokens(content) - estimate_tokens(compressed)
        if saved <= 0:
            continue
        msg["content"] = compressed
        total -= saved
    return messages


def _recent_history(history, rounds=None):
    rounds = rounds or config.HISTORY_REPLAY_ROUNDS
    clean = []
    for message in history or []:
        role = message.get("role")
        content = str(message.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            clean.append({"role": role, "content": content})
    return clean[-rounds * 2:]


def _recall_memories(owner_id, session_id, query, project_scope_id=""):
    """Only recall this owner's user, current project, and current session facts."""
    if not owner_id:
        return []
    items = memory_store.search(owner_id, query, scope="user", limit=8)
    if project_scope_id:
        items.extend(item for item in memory_store.search(
            owner_id, query, scope="project", scope_id=project_scope_id, limit=8,
        ) if memory_writer.file_memory_is_current(item))
    if session_id:
        items.extend(memory_store.search(
            owner_id, query, scope="session", scope_id=session_id, limit=8,
        ))
    by_key = {}
    for item in items:
        # 查询先放 user 再放 session；更窄的 session 事实覆盖用户默认值。
        by_key[item.key] = item
    return list(by_key.values())


def _context_policy():
    """按配置选择兼容预算或显式 3k/4k/6k 安全策略。"""
    profile = getattr(config, "CONTEXT_POLICY_PROFILE", "legacy")
    if profile in {"3k", "4k", "6k"}:
        return ContextPolicy.from_profile(profile)
    return ContextPolicy(
        total_budget=config.PROMPT_CONTEXT_TOKENS,
        output_reserve=config.OUTPUT_TOKEN_RESERVE,
        safety_margin=getattr(config, "CONTEXT_SAFETY_MARGIN", 0),
    )


def _context_pack_trace(
    builder, pack, messages, *, required_sections=None, duration_seconds=None,
):
    validation = builder.validate(
        pack,
        messages=messages,
        required_sections=required_sections,
    )
    data = pack.to_dict()
    data["validation"] = validation.to_dict()
    data["policy"] = {
        "total_budget": builder.policy.total_budget,
        "effective_limit": builder.policy.effective_limit,
        "input_budget": builder.policy.input_budget,
        "output_reserve": builder.policy.output_reserve,
        "safety_margin": builder.policy.safety_margin,
        "pressure": builder.policy.pressure(pack.total_estimated_tokens),
    }
    data["tokenizer"] = tokenizer_info()
    if duration_seconds is not None:
        data["context_build_seconds"] = round(max(0.0, duration_seconds), 6)
    return data


def _build_prompt_messages(state, budget, history=None, skill=None, expert=None, step_state=""):
    started = time.perf_counter()
    builder = PromptContextBuilder(policy=_context_policy())
    summary_builder = RollingSummaryBuilder(
        recent_messages=max(2, config.HISTORY_REPLAY_ROUNDS * 2),
        trigger_tokens=max(1, builder.policy.input_budget // 4),
    )
    previous_summary = getattr(state, "history_summary", None)
    summary_generator = getattr(state, "summary_generator", None)
    if summary_generator is None:
        summary_generator = DeterministicSummaryGenerator(summary_builder)
    candidate_summary = summary_generator.generate(
        history,
        previous=getattr(state, "history_summary", None),
        focus=str(getattr(state, "goal", "") or ""),
    )
    if candidate_summary is not None:
        quality = evaluate_summary(
            candidate_summary,
            previous=previous_summary,
            max_tokens=summary_builder.max_summary_tokens,
        )
        state.summary_quality = quality.to_dict()
        summary = choose_summary(candidate_summary, previous_summary, quality)
        if summary is candidate_summary:
            state.history_summary = (
                candidate_summary.to_dict()
                if hasattr(candidate_summary, "to_dict")
                else dict(candidate_summary)
            )
    else:
        state.summary_quality = {
            "accepted": True,
            "decision": "reuse_previous" if previous_summary else "no_summary_needed",
            "reason_codes": [],
        }
        summary = previous_summary
    summary_data = (
        summary.to_dict() if hasattr(summary, "to_dict") else summary
    )
    # 专家覆盖人设与技能提示：专家存在时，人设用专家 system_prompt，
    # 技能提示用专家启用技能集的并集；否则沿用默认人设 + 单技能提示。
    system_prompt = expert.system_prompt if expert else SYSTEM_PROMPT
    if expert and expert.skills:
        skill_prompt = tools.get_skill_prompts_union(expert.skills)
    else:
        skill_prompt = tools.get_skill_prompt(skill)
    pack = builder.build(
        system=system_prompt,
        skill=skill_prompt,
        goal=state.goal,
        history=_recent_history(history),
        summary=summary_data,
        memory=getattr(state, "memory_items", []),
        step_state=step_state,
        ledger=budget,
        stage="direct" if state.mode == "direct" else "react",
    )
    messages = builder.to_messages(pack)
    state.context_packs.append(
        _context_pack_trace(
            builder, pack, messages,
            duration_seconds=time.perf_counter() - started,
        )
    )
    return messages


def _record_prompt_pack(state, budget, messages, stage):
    """记录实际发给模型的消息，不改变其顺序或角色。"""
    started = time.perf_counter()
    builder = PromptContextBuilder(policy=_context_policy())
    pack = builder.snapshot_messages(messages, ledger=budget, stage=stage)
    state.context_packs.append(
        _context_pack_trace(
            builder, pack, messages, required_sections=[],
            duration_seconds=time.perf_counter() - started,
        )
    )
    return pack


_TOOL_CALL_COUNTS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _tool_result_content(action, observation, budget) -> str:
    """组装进上下文的工具结果正文（书 2.4.7 + 2.6 状态栏）。

    - 外部工具（rag_search / mcp__ / connector.）包来源标记，本地工具原样；
    - 末尾追加代码维护的调用计数（书实验 2-9 的工具调用计数器）——模型自己
      数不准调用次数，由框架直接告诉它；随事件追加在末尾，不破坏缓存前缀。
    """
    if _is_external_tool(action.name):
        content = wrap_external_content(action.name, observation.content)
    else:
        content = str(observation.content or "")
    counts = _TOOL_CALL_COUNTS.get(budget)
    if counts is None:
        counts = {}
        _TOOL_CALL_COUNTS[budget] = counts
    counts[action.name] = counts.get(action.name, 0) + 1
    return f"{content}\n\n[元信息] 工具 {action.name} 本次任务第 {counts[action.name]} 次调用"


def _same_call_twice(last_sig, tool_calls):
    signatures = [
        (c.get("function", {}).get("name"), c.get("function", {}).get("arguments"))
        for c in tool_calls
    ]
    return signatures and signatures == last_sig


def _execute_drive_action(
    action, runtime, *, skill, work_root, run_controller=None,
    checkpoint_callback=None, operation_ledger=False, emit=None,
    validation_error=None, approval_granted=False, run_guard=None, lease_owner=None,
):
    """执行已完成解析的动作；审批和副作用登记都必须先于 Adapter。"""
    before_execute = None
    if operation_ledger and action.risk == "high" and run_controller is not None:
        def before_execute():
            if run_guard is not None:
                run_guard()
            if lease_owner is None:
                checkpoint_store.record_operation_started(
                    run_controller.state.run_id, action,
                )
            else:
                checkpoint_store.record_operation_started(
                    run_controller.state.run_id, action,
                    lease_owner=lease_owner,
                )
    execution = runtime.execute(
        action,
        skill=skill,
        context={"work_root": work_root},
        validation_error=validation_error,
        approval_granted=approval_granted,
        before_execute=before_execute,
        cancel_check=_tool_cancel_check(run_guard),
    )
    if execution.status == "approval_required":
        if run_controller is not None and execution.approval is not None:
            run_controller.set_pending_approval(
                execution.approval.id,
                action_fingerprint(action),
                action.operation_id,
            )
        return execution, None

    return execution, _finalize_drive_execution(
        action,
        execution,
        work_root=work_root,
        run_controller=run_controller,
        checkpoint_callback=checkpoint_callback,
        operation_ledger=operation_ledger,
    )


def _tool_cancel_check(run_guard):
    """把 Agent 的取消/租约异常转换为 Runtime 控制信号。"""
    if run_guard is None:
        return None

    def check():
        try:
            run_guard()
        except (checkpoint_store.RunCancelledError, checkpoint_store.LeaseLostError) as err:
            raise ToolCancelled(str(err)) from err

    return check


def _record_progress_signal(
    tracker, action, observation, *, before_state=None, after_state=None,
    replayed=False, retry_budget_remaining=0, trace=None, round_no=0, tag="",
    emit=None, budget=None,
):
    """Record compact progress evidence without putting raw tool output in Trace."""
    signal = tracker.evaluate(
        action,
        observation,
        before_state=before_state,
        after_state=after_state,
        replayed=replayed,
        retry_budget_remaining=retry_budget_remaining,
    )
    payload = signal.to_dict()
    budget_snapshot = {}
    if budget is not None:
        snapshot = budget.snapshot()
        budget_snapshot = {
            key: snapshot.get(key)
            for key in (
                "limit", "unit", "token_budget", "seconds_budget", "tokens",
                "used", "remaining", "remaining_ratio", "ratio", "reason", "pressure",
            )
        }
    if trace is not None:
        trace.append({
            "round": round_no,
            "step": tag,
            "action": "progress_evaluated",
            "tool": action.name,
            "action_id": action.id,
            "operation_id": action.operation_id,
            "budget_snapshot": budget_snapshot,
            **payload,
        })
    if emit:
        emit({
            "type": "progress_evaluated",
            "action_id": action.id,
            "step_id": action.step_id,
            "budget_snapshot": budget_snapshot,
            **payload,
        })
        emit({
            "type": "loop_decision",
            "action_id": action.id,
            "step_id": action.step_id,
            "classification": signal.classification,
            "streak": signal.streak,
            "decision": signal.decision,
            "reason": signal.reason,
            "budget_snapshot": budget_snapshot,
        })
    return signal


def _finalize_drive_execution(
    action, execution, *, work_root, run_controller=None,
    checkpoint_callback=None, operation_ledger=False, lease_owner=None,
):
    """把 Runtime 结果写成 Observation 并完成状态/ledger 收尾。"""

    result = execution.result
    was_truncated = execution.truncated
    if len(result) > MAX_RESULT_CHARS:
        result = result[:MAX_RESULT_CHARS] + "\n…（结果过长已截断）"
        was_truncated = True
    effect_status = execution.error.outcome if execution.error is not None else None
    observation = _observation_from_result(
        action,
        result,
        seconds=execution.duration_seconds,
        error_kind=execution.error_kind,
        truncated=was_truncated,
        work_root=work_root,
        error=execution.error,
        effect_status=effect_status,
    )
    if run_controller is not None:
        run_controller.record_observation(observation)
        if observation.file_effect:
            effects = run_controller.state.context_snapshot.setdefault("file_effects", [])
            if not any(effect.get("action_id") == action.id for effect in effects):
                effects.append({
                    **observation.file_effect,
                    "action_id": action.id,
                    "operation_id": action.operation_id,
                })
                del effects[:-10]
        if operation_ledger and action.risk == "high" and execution.decision == "allow":
            try:
                if lease_owner is None:
                    checkpoint_store.record_operation_observation(
                        run_controller.state.run_id, observation,
                    )
                else:
                    checkpoint_store.record_operation_observation(
                        run_controller.state.run_id, observation,
                        lease_owner=lease_owner,
                    )
            except checkpoint_store.LeaseLostError:
                # 结果保留在当前调用栈；失去所有权的 worker 不能再把它写入
                # operation ledger，下一次恢复会按 unknown/replay 规则处理。
                pass
        if checkpoint_callback is not None:
            checkpoint_callback(False)
    return observation


def _parallel_drive_batch(
    calls, runtime, *, skill, messages, trace, round_no, tag, emit,
    run_controller=None, checkpoint_callback=None, operation_ledger=False,
    progress_tracker=None, budget=None, step=None, ledger_adapter=None,
    run_guard=None, lease_owner=None, event_sink=None,
):
    """尝试批量执行同一轮的独立只读动作；不满足条件就交回串行路径。"""
    actions = []
    before_states = []
    for call in calls:
        try:
            action = _tool_action_from_call(call, step_id=step.id if step else None)
        except (json.JSONDecodeError, TypeError, ValueError):
            return None
        if not action.operation_id:
            action.operation_id = stable_operation_id(action)
        if run_controller is not None and not run_controller.should_execute(action):
            return None
        if not runtime.can_parallel(action, skill=skill):
            return None
        actions.append(action)
        before_states.append(
            progress_state_snapshot(run_controller.state)
            if run_controller is not None else None
        )
    if len(actions) < 2:
        return None

    for action in actions:
        if run_controller is not None:
            run_controller.begin_action(action)
        if emit:
            emit({"type": "tool_start", "name": action.name, "args": action.args,
                  "action_id": action.id, "operation_id": action.operation_id,
                  "attempt": runtime.attempt_number(action), "parallel": True})
    executions = runtime.execute_many(
        actions,
        skill=skill,
        context={"work_root": str(tools.get_work_dir().resolve())},
        cancel_check=_tool_cancel_check(run_guard),
    )
    if any(execution.status == "cancelled" for execution in executions):
        return "cancelled"
    stop_decision = None
    stop_signal = None
    for action, execution, before_state in zip(actions, executions, before_states):
        observation = _finalize_drive_execution(
            action,
            execution,
            work_root=str(tools.get_work_dir().resolve()),
            run_controller=run_controller,
            checkpoint_callback=checkpoint_callback,
            operation_ledger=operation_ledger,
            lease_owner=lease_owner,
        )
        _record_step_observation(step, observation, ledger_adapter)
        if progress_tracker is not None:
            signal = _record_progress_signal(
                progress_tracker, action, observation,
                before_state=before_state,
                after_state=(run_controller.state if run_controller is not None else None),
                retry_budget_remaining=runtime.retry_budget_remaining(action),
                trace=trace, round_no=round_no, tag=tag, emit=emit, budget=budget,
            )
            if signal.decision == "alternative":
                messages.append({
                    "role": "user",
                    "content": (
                        f"工具 {action.name} 最近一次没有带来新的任务进展。"
                        "下一步请换参数、换工具或换路径，不要重复完全相同的动作。"
                    ),
                })
            elif signal.decision in ("replan", "pause") and stop_decision is None:
                stop_decision = signal.decision
                stop_signal = signal
        messages.append({
            "role": "tool", "tool_call_id": action.id,
            "content": _tool_result_content(action, observation, budget),
        })
        if emit:
            emit({"type": "tool_result", "name": action.name,
                  "preview": observation.summary, "action_id": observation.action_id,
                  "operation_id": observation.operation_id,
                  "attempt": execution.attempt,
                  "duration_seconds": observation.duration_seconds,
                  "ok": observation.ok, "error_kind": observation.error_kind,
                  "retryable": observation.retryable, "truncated": observation.truncated,
                  "parallel": True})
        if event_sink is not None and action.name == "rag_search":
            _emit_rag_retrieved(event_sink)
        trace.append({
            "round": round_no, "step": tag, "action": "tool", "tool": action.name,
            "args": action.args, "result_preview": _brief(observation.content, 80),
            "seconds": observation.duration_seconds, "action_id": observation.action_id,
            "operation_id": observation.operation_id, "attempt": execution.attempt,
            "ok": observation.ok, "error_kind": observation.error_kind,
            "retryable": observation.retryable, "truncated": observation.truncated,
            "parallel": True,
            "execution_decision": execution.decision,
            "capability_kind": execution.capability.kind if execution.capability else None,
            "capability_risk": execution.capability.risk if execution.capability else None,
        })
    if stop_decision is not None:
        trace.append({
            "round": round_no, "step": tag, "action": "loop_control",
            "decision": stop_decision,
            "classification": stop_signal.classification if stop_signal else None,
            "reason": stop_signal.reason if stop_signal else "",
        })
        return "loop_replan" if stop_decision == "replan" else "loop_pause"
    return True


def _emit_rag_retrieved(event_sink):
    """Wave 5：把最近一次 RAG 检索的命中（path/行号/标题/分数）发成结构化事件。

    检索引擎保持纯标准库、不依赖 pydantic，所以命中信息由 agent_loop 在这里读出来、
    转成 RunEvent（不在 rag 模块里发），避免 Rag 引擎反向依赖契约层。
    """
    svc = tools.rag.get_default_service()
    # 先判"最近一次是否被拒答门拦下"：plan 模式实测会拿整句步骤目标当 query，
    # 置信度被稀释到门下（0.041 < 0.062），build_context 不写日志，旧逻辑在这里
    # 拿到空日志就静默 return —— 评测端看到 0 事件，与"没调工具"无法区分。
    gated = svc.last_gated()
    if gated is not None:
        g_query, g_conf, g_hits = gated
        event_sink.emit(
            "rag_retrieved", query=g_query, hit_count=0, hits=[],
            gated=True, gate_confidence=g_conf, gate_hit_count=g_hits,
        )
        return
    last = svc.last_retrieval()
    if not last:
        return
    query, hits, _citations = last
    hit_payloads = [
        {
            "path": h.document,
            "line": h.start_line,
            "end_line": h.end_line,
            "heading": h.section,
            "score": round(float(h.score), 4),
        }
        for h in hits
    ]
    event_sink.emit("rag_retrieved", query=query, hit_count=len(hit_payloads), hits=hit_payloads)


def _emit_citations(event_sink, answer):
    """Wave 5：发 citation_emitted（逐条）+ citation_audit（本次汇总）。

    判据从"来源被提及"改成"真的引用且对得上"：
      旧判据是 `h.document in answer or h.section in answer` —— 模型只要提一嘴文件名
      就算一次引用，citation_count 虚高到没法用（实测历史 1164 条消息里连一个
      [C 标记都没有，说明它从未被真正使用过）。
      新判据两步：先要回答里出现显式 `[C#]` 标记（素材本来就是带编号交给模型的），
      再核对带标记的那句话与被引块的 term 覆盖率，覆盖不足记为 unsupported。
    unsupported 才是真正要盯的幻觉信号：模型举了出处，但那句话不落在这份素材上。
    """
    svc = tools.rag.get_default_service()
    result = citation_grounding.audit(answer, svc.retrieval_log)
    for row in result["grounded"]:
        event_sink.emit("citation_emitted", grounded=True, **row)
    for row in result["unsupported"]:
        event_sink.emit("citation_emitted", grounded=False, **row)
    if result["cited_count"]:
        event_sink.emit(
            "citation_audit",
            cited=result["cited_count"],
            grounded=result["grounded_count"],
            unsupported=result["unsupported_count"],
            ambiguous=result["ambiguous_count"],
            grounded_rate=result["citation_grounded_rate"],
            mentioned_only=result["mentioned_only_count"],
            retrieval_rounds=result["retrieval_rounds"],
        )


def _drive(messages, budget, trace, max_rounds, verbose=False, tag="", emit=None, skill=None,
           context_packs=None, run_controller=None, checkpoint_callback=None,
           operation_ledger=False, tool_runtime=None, approved_action=None,
           approval_id=None, step=None, ledger_adapter=None, run_guard=None,
           lease_owner=None, model=None, connectors=None, event_sink=None):
    """跑一个"想—做—看"的小循环（ReAct）。

    direct/react 模式整体用它（6 轮），plan 模式的单步也用它（3 轮）。
    **重试就在它内部**——工具报错时模型自己会换参数再试，不需要外面再加一层 RETRY。

    emit：可选的事件回调（流式输出用）。传了就把"调了什么工具、返回了什么、
    模型正在吐什么字"实时报出去；不传则行为与原来完全一致。

    skill：按技能过滤工具清单（见 tools.get_tool_specs）。
    model：专家下传的模型档位覆盖元组 (name, url)；None = 用全局。
    connectors：专家下传的连接器收窄列表；None/空 = 不收窄。
    """
    tool_specs = tools.get_tool_specs(skill, connectors=connectors)
    runtime = tool_runtime or ToolRuntime()
    on_delta = (lambda chunk: emit({"type": "delta", "text": chunk})) if emit else None
    last_sig = None
    repeat_hits = 0
    progress_tracker = ProgressTracker()
    stopped_by = "done"
    text = ""
    rounds = 0

    def _guard_stop():
        if run_guard is None:
            return None
        try:
            run_guard()
        except checkpoint_store.RunCancelledError as err:
            return {
                "text": f"运行已取消：{err.reason}",
                "rounds": rounds,
                "stopped_by": "cancelled",
            }
        except checkpoint_store.LeaseLostError as err:
            return {
                "text": "运行租约已被其他 worker 接管，本轮已停止。",
                "rounds": rounds,
                "stopped_by": "lease_lost",
            }
        return None

    # 用户批准后直接执行 checkpoint 中的原动作；模型只在拿到结果后继续，
    # 不再让模型重新猜一次工具名和参数。
    if approved_action is not None:
        action = approved_action
        before_state = progress_state_snapshot(run_controller.state) if run_controller is not None else None
        if checkpoint_callback is not None:
            if checkpoint_callback(True) is False:
                return _guard_stop() or {
                    "text": "运行已停止。", "rounds": rounds, "stopped_by": "cancelled",
                }
        execution, observation = _execute_drive_action(
            action,
            runtime,
            skill=skill,
            work_root=str(tools.get_work_dir().resolve()),
            run_controller=run_controller,
            checkpoint_callback=checkpoint_callback,
            operation_ledger=operation_ledger,
            emit=emit,
            approval_granted=True,
            run_guard=run_guard,
            lease_owner=lease_owner,
        )
        if execution.status == "approval_required":
            return {
                "text": execution.approval.preview if execution.approval else "需要确认工具操作。",
                "rounds": 0,
                "stopped_by": "approval_required",
                "ask": {
                    "question": execution.approval.preview if execution.approval else "需要确认工具操作。",
                    "trigger": "tool_approval",
                    "input_kind": "tool_approval",
                },
            }
        if observation is not None:
            _record_step_observation(step, observation, ledger_adapter)
            signal = _record_progress_signal(
                progress_tracker, action, observation,
                before_state=before_state,
                after_state=(run_controller.state if run_controller is not None else None),
                retry_budget_remaining=runtime.retry_budget_remaining(action),
                trace=trace, round_no=0, tag=tag, emit=emit, budget=budget,
            )
            messages.append({
                "role": "assistant", "content": "",
                "tool_calls": [{
                    "id": action.id,
                    "type": "function",
                    "function": {"name": action.name, "arguments": json.dumps(action.args, ensure_ascii=False)},
                }],
            })
            messages.append({
                "role": "tool", "tool_call_id": action.id,
                "content": _tool_result_content(action, observation, budget),
            })
            trace.append({
                "round": 0, "step": tag, "action": "tool", "tool": action.name,
                "args": action.args, "result_preview": _brief(observation.content, 80),
                "seconds": observation.duration_seconds, "action_id": observation.action_id,
                "operation_id": observation.operation_id,
                "attempt": execution.attempt,
                "ok": observation.ok, "error_kind": observation.error_kind,
                "retryable": observation.retryable, "truncated": observation.truncated,
                "status": "approved_resume",
            })
            if observation.effect_status == "unknown":
                return {
                    "text": observation.content,
                    "rounds": 0,
                    "stopped_by": "unknown_operation_result",
                    "ask": {
                        "question": f"操作 {action.operation_id} 的结果仍不确定，请明确回复“已完成”或“未完成”。",
                        "trigger": "unknown_operation_result",
                        "input_kind": "operation_confirmation",
                    },
                }

    for round_no in range(1, max_rounds + 1):
        rounds = round_no
        stopped = _guard_stop()
        if stopped is not None:
            return stopped
        reason = budget.reason()
        if reason:
            stopped_by = reason
            trace.append({"round": round_no, "step": tag, "action": reason})
            break

        _trim(messages)
        if context_packs is not None and any(m.get("role") == "tool" for m in messages):
            context_started = time.perf_counter()
            builder = PromptContextBuilder(policy=_context_policy())
            prepared, pack = builder.prepare_messages(
                messages, ledger=budget, stage="react"
            )
            messages[:] = prepared
            context_packs.append(
                _context_pack_trace(
                    builder, pack, prepared, required_sections=[],
                    duration_seconds=time.perf_counter() - context_started,
                )
            )
        if verbose:
            print(f"        [第 {round_no} 轮] 上下文约 {_estimate_message_tokens(messages)} tokens")

        try:
            turn = model_client.chat(messages, tools=tool_specs, on_delta=on_delta, **_model_kwargs(model))
        except model_client.ModelError as err:
            stopped_by = "error"
            text = f"[模型调用失败] {err}"
            trace.append({"round": round_no, "step": tag, "action": "error",
                          "result_preview": _brief(err, 80)})
            break
        _record_model_call(
            trace, turn, stage=tag or "react", round_no=round_no, emit=emit,
        )
        stopped = _guard_stop()
        if stopped is not None:
            return stopped
        budget.spend(turn["tokens"], stage="react")

        if budget.reason() == "time_budget":
            stopped_by = "time_budget"
            trace.append({"round": round_no, "step": tag, "action": "time_budget"})
            break

        if not turn["tool_calls"]:
            text = turn["text"] or ""
            trace.append({"round": round_no, "step": tag, "action": "answer",
                          "seconds": turn["seconds"]})
            break

        if _same_call_twice(last_sig, turn["tool_calls"]):
            repeat_hits += 1
            last_progress = progress_tracker.history[-1]["classification"] if progress_tracker.history else None
            if repeat_hits >= MAX_SAME_CALL - 1 and last_progress not in (
                "progress", "repeat_with_progress", "retryable_failure"
            ):
                stopped_by = "loop_detected"
                text = "我发现自己卡在同一个操作上了，为避免反复无效尝试已停下。请换个说法或补充一点信息。"
                trace.append({"round": round_no, "step": tag, "action": "loop_detected"})
                break
        else:
            repeat_hits = 0

        messages.append({
            "role": "assistant",
            "content": turn["text"] or "",
            "tool_calls": turn["tool_calls"],
        })

        parallel_handled = _parallel_drive_batch(
            turn["tool_calls"], runtime,
            skill=skill, messages=messages, trace=trace, round_no=round_no,
            tag=tag, emit=emit, run_controller=run_controller,
            checkpoint_callback=checkpoint_callback,
            operation_ledger=operation_ledger,
            progress_tracker=progress_tracker,
            budget=budget,
            step=step,
            ledger_adapter=ledger_adapter,
            run_guard=run_guard,
            lease_owner=lease_owner,
            event_sink=event_sink,
        )
        if parallel_handled:
            if parallel_handled in ("loop_replan", "loop_pause", "cancelled"):
                stopped_by = parallel_handled
                text = (
                    "检测到连续无进展，已停止当前并行工具路径，交给上层重新规划。"
                    if parallel_handled == "loop_replan"
                    else "运行已取消。" if parallel_handled == "cancelled"
                    else "检测到连续无进展，已暂停当前并行工具路径。"
                )
                return {"text": text, "rounds": rounds, "stopped_by": stopped_by}
            last_sig = [
                (c.get("function", {}).get("name"), c.get("function", {}).get("arguments"))
                for c in turn["tool_calls"]
            ]
            continue

        for call in turn["tool_calls"]:
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            raw_args = fn.get("arguments") or "{}"
            replayed = False
            replayed_observation = None
            execution = None
            observation = None
            work_root = str(tools.get_work_dir().resolve())
            validation_error = None
            before_state = progress_state_snapshot(run_controller.state) if run_controller is not None else None
            try:
                action = _tool_action_from_call(call, step_id=step.id if step else None)
            except (json.JSONDecodeError, TypeError, ValueError):
                action = ToolAction(
                    id=call.get("id") or f"call_{round_no}",
                    name=name,
                    args={},
                )
                validation_error = ToolError(
                    code="invalid_arguments",
                    safe_message="工具参数必须是合法的 JSON 对象。",
                    outcome="not_started",
                )
            else:
                if not action.operation_id:
                    action.operation_id = stable_operation_id(action)
                if run_controller is not None and not run_controller.should_execute(action):
                    previous = run_controller.state.last_observation
                    if previous is not None and previous.action_id == action.id:
                        replayed_observation = previous
                    else:
                        replayed_observation = ToolObservation(
                            action_id=action.id, operation_id=action.operation_id, tool=action.name, ok=True,
                            content="[检查点恢复] 该动作已完成，未重复执行。",
                            summary="该动作已完成，未重复执行",
                        )
                    replayed = True
                else:
                    if run_controller is not None:
                        run_controller.begin_action(action)
                        if checkpoint_callback is not None:
                            if checkpoint_callback(action.risk == "high") is False:
                                return _guard_stop() or {
                                    "text": "运行已停止。", "rounds": rounds,
                                    "stopped_by": "cancelled",
                                }
                    if emit:
                        emit({"type": "tool_start", "name": action.name, "args": action.args,
                              "action_id": action.id,
                              "operation_id": action.operation_id,
                              "attempt": runtime.attempt_number(action)})
                    execution, observation = _execute_drive_action(
                        action,
                        runtime,
                        skill=skill,
                        work_root=work_root,
                        run_controller=run_controller,
                        checkpoint_callback=checkpoint_callback,
                        operation_ledger=operation_ledger,
                        emit=emit,
                        validation_error=validation_error,
                        run_guard=run_guard,
                        lease_owner=lease_owner,
                    )
                    stopped = _guard_stop()
                    if stopped is not None:
                        return stopped
                    if execution.status == "approval_required":
                        question = execution.approval.preview if execution.approval else "需要确认工具操作。"
                        trace.append({
                            "round": round_no, "step": tag, "action": "tool",
                            "tool": action.name, "args": action.args,
                            "action_id": action.id, "ok": False,
                            "operation_id": execution.operation_id,
                            "attempt": execution.attempt,
                            "error_kind": execution.error_kind,
                            "approval_id": execution.approval.id if execution.approval else None,
                            "status": "approval_required",
                        })
                        return {
                            "text": question,
                            "rounds": rounds,
                            "stopped_by": "approval_required",
                            "ask": {
                                "question": question,
                                "trigger": "tool_approval",
                                "input_kind": "tool_approval",
                            },
                        }
            if replayed_observation is not None:
                observation = replayed_observation.model_copy(
                    update={"duration_seconds": turn["seconds"]}
                )
            elif observation is None:
                execution, observation = _execute_drive_action(
                    action,
                    runtime,
                    skill=skill,
                    work_root=work_root,
                    run_controller=run_controller,
                    checkpoint_callback=checkpoint_callback,
                    operation_ledger=operation_ledger,
                    emit=emit,
                    validation_error=validation_error,
                    run_guard=run_guard,
                    lease_owner=lease_owner,
                )

            _record_step_observation(step, observation, ledger_adapter)
            signal = _record_progress_signal(
                progress_tracker, action, observation,
                before_state=before_state,
                after_state=(run_controller.state if run_controller is not None else None),
                replayed=replayed,
                retry_budget_remaining=runtime.retry_budget_remaining(action),
                trace=trace, round_no=round_no, tag=tag, emit=emit, budget=budget,
            )

            messages.append({
                "role": "tool",
                "tool_call_id": action.id,
                "content": _tool_result_content(action, observation, budget),
            })
            if emit:
                emit({"type": "tool_result", "name": action.name,
                      "preview": observation.summary, "action_id": observation.action_id,
                      "operation_id": observation.operation_id,
                      "attempt": execution.attempt if execution is not None else 0,
                      "duration_seconds": observation.duration_seconds,
                      "ok": observation.ok, "error_kind": observation.error_kind,
                      "retryable": observation.retryable,
                      "truncated": observation.truncated})
            if event_sink is not None and action.name == "rag_search":
                _emit_rag_retrieved(event_sink)
            trace.append({
                "round": round_no, "step": tag, "action": "tool", "tool": action.name,
                "args": action.args, "result_preview": _brief(observation.content, 80),
                "seconds": observation.duration_seconds, "action_id": observation.action_id,
                "operation_id": observation.operation_id,
                "attempt": execution.attempt if execution is not None else 0,
                "ok": observation.ok, "error_kind": observation.error_kind,
                "retryable": observation.retryable, "truncated": observation.truncated,
                **({
                    "execution_decision": execution.decision,
                    "capability_kind": execution.capability.kind,
                    "capability_risk": execution.capability.risk,
                } if execution is not None and execution.capability is not None else {}),
                **({"file_effect": observation.file_effect} if observation.file_effect else {}),
                **({"status": "checkpoint_replay"} if replayed else {}),
            })
            if observation.effect_status == "unknown":
                return {
                    "text": observation.content,
                    "rounds": rounds,
                    "stopped_by": "unknown_operation_result",
                    "ask": {
                        "question": f"操作 {action.operation_id} 的结果仍不确定，请明确回复“已完成”或“未完成”。",
                        "trigger": "unknown_operation_result",
                        "input_kind": "operation_confirmation",
                    },
                }
            if signal.decision == "alternative":
                guidance = (
                    f"工具 {action.name} 最近一次没有带来新的任务进展。"
                    "下一步请换参数、换工具或换路径，不要重复完全相同的动作。"
                )
                messages.append({"role": "user", "content": guidance})
                trace.append({
                    "round": round_no, "step": tag, "action": "loop_guidance",
                    "decision": "alternative", "reason": signal.reason,
                })
            elif signal.decision in ("replan", "pause"):
                stopped_by = "loop_replan" if signal.decision == "replan" else "loop_pause"
                text = (
                    "检测到连续无进展，已停止当前工具路径，交给上层重新规划。"
                    if signal.decision == "replan"
                    else "检测到连续无进展，已暂停当前工具路径。"
                )
                trace.append({
                    "round": round_no, "step": tag, "action": "loop_control",
                    "decision": signal.decision, "classification": signal.classification,
                    "reason": signal.reason,
                })
                return {"text": text, "rounds": rounds, "stopped_by": stopped_by}
            if verbose:
                print(f"        调用 {action.name}({json.dumps(action.args, ensure_ascii=False)})")
                print(f"        → {_brief(observation.content, 70)}")

        last_sig = [
            (c.get("function", {}).get("name"), c.get("function", {}).get("arguments"))
            for c in turn["tool_calls"]
        ]

    else:
        stopped_by = "max_rounds"
        if verbose:
            print(f"        [收口] 已达 {max_rounds} 轮，要求模型基于已有信息直接作答")
        messages.append({
            "role": "user",
            "content": "已经查得差不多了，请直接基于上面的信息作答，不要再调用工具。",
        })
        try:
            turn = model_client.chat(messages, on_delta=on_delta, **_model_kwargs(model))
            _record_model_call(
                trace, turn, stage="summary", round_no=round_no, emit=emit,
            )
            budget.spend(turn["tokens"], stage="summary")
            text = turn["text"] or "（信息不足，暂时无法回答）"
        except model_client.ModelError as err:
            text = f"[收口失败] {err}"

    return {"text": text, "rounds": rounds, "stopped_by": stopped_by}


def _make_plan(state, lessons_text, budget, trace, verbose=False, emit=None, model=None):
    """PLAN 动作。失败不抛异常，退化成单步（等价于 ReAct），功能不丢。"""
    prompt = PLAN_PROMPT.format(
        max_steps=config.MAX_STEPS, lessons=lessons_text or "", goal=state.goal
    )
    messages = [{"role": "user", "content": prompt}]
    _record_prompt_pack(state, budget, messages, "plan")
    try:
        turn = model_client.chat(messages, **_model_kwargs(model))
    except model_client.ModelError as err:
        trace.append({"round": 0, "action": "plan", "status": "plan_error",
                      "result_preview": _brief(err, 60)})
        state.plan = [Step(id=1, goal=state.goal)]
        _reset_task_ledger_adapter(state)
        return "plan_error"
    _record_model_call(trace, turn, stage="plan", emit=emit)
    budget.spend(turn["tokens"], stage="plan")

    data = _parse_json_object(turn["text"])
    specs = _step_specs_from_json(data, config.MAX_STEPS) if data else []

    if not specs:
        status = "plan_unparsable" if data else "plan_no_json"
        trace.append({"round": 0, "action": "plan", "status": status,
                      "result_preview": _brief(turn["text"], 80)})
        state.plan = [Step(id=1, goal=state.goal)]
        _reset_task_ledger_adapter(state)
        return status

    state.plan = [
        Step(
            id=i,
            goal=spec["goal"],
            acceptance_criteria=spec["acceptance_criteria"],
        )
        for i, spec in enumerate(specs, 1)
    ]
    _reset_task_ledger_adapter(state)
    trace.append({"round": 0, "action": "plan", "status": "ok",
                  "result_preview": " | ".join(s.goal for s in state.plan)[:200]})
    if verbose:
        print("        [计划] 拆出 {} 步：{}".format(
            len(state.plan), " → ".join(_brief(s.goal, 18) for s in state.plan)))
    return "ok"


def _carried_context(steps, before_id, limit=None):
    """把前面几步的结果压成一小段（压扁，不是原样带——带原文就失去隔离意义了）。"""
    limit = limit or config.CARRY_CHARS
    lines = []
    for s in steps:
        if s.id >= before_id or s.status != "done":
            continue
        if isinstance(s, PlanStep):
            parts = []
            if s.summary:
                parts.append("摘要：" + _brief(s.summary, limit))
            if s.facts:
                parts.append("事实：" + "；".join(s.facts))
            if s.evidence:
                parts.append("证据：" + "；".join(s.evidence))
            if s.errors:
                parts.append("错误：" + "；".join(s.errors))
            if s.unresolved:
                parts.append("待解决：" + "；".join(s.unresolved))
            content = _brief(" | ".join(parts), limit)
        else:
            content = _brief(getattr(s, "result", ""), limit)
        if content:
            lines.append(f"- {s.goal}：{content}")
    return "\n".join(lines)


def _execute(
    state, budget, trace, verbose=False, emit=None, skill=None, history=None,
    run_controller=None, checkpoint_callback=None, operation_ledger=False,
    tool_runtime=None, approved_action=None, approval_id=None, run_guard=None,
    lease_owner=None, expert=None, model=None, event_sink=None,
):
    """EXECUTE 动作。

    direct/react 模式：整件事当成一步跑（ReAct，最多 6 轮）。
    plan 模式：跑当前第一个 pending 步骤，**用独立的一小段消息账本**，
    只装"总目标 + 当前这步 + 前序步骤的精简结果 + 这步自己的工具结果"。

    expert：专家 manifest（见 expert_store）。非 None 时，人设/技能提示/工具可见集
    以专家为准；max_turns 收紧本轮轮次预算。

    history：跨请求的对话历史（组件④给），放在 system 之后、当前问题之前，
    让模型记得之前聊过什么——但只保留最近几轮，旧的不回放。
    """
    # 专家启用多技能时，工具可见集 = 各技能 allowed_tools 的并集（get_skill_tools 已支持列表）。
    if expert and expert.skills:
        effective_skill_filter = list(expert.skills)
    elif skill:
        effective_skill_filter = [skill]
    else:
        effective_skill_filter = []
    max_rounds = expert.max_turns if (expert and expert.max_turns) else MAX_ROUNDS
    # 专家连接器收窄：非空时只暴露指定连接器的工具；空/None = 不收窄。
    connectors = expert.connectors if (expert and expert.connectors) else None
    if not state.plan:
        # 没有计划 → 说明是 direct / react 模式，整件事一步跑完
        messages = _build_prompt_messages(state, budget, history=history, skill=skill, expert=expert)
        give_tools = state.mode != "direct"
        out = (_drive(messages, budget, trace, max_rounds, verbose, emit=emit,
                      skill=effective_skill_filter, model=model, connectors=connectors,
                      context_packs=state.context_packs, run_controller=run_controller,
                      checkpoint_callback=checkpoint_callback,
                      operation_ledger=operation_ledger, tool_runtime=tool_runtime,
                      approved_action=approved_action, approval_id=approval_id,
                      run_guard=run_guard, lease_owner=lease_owner, event_sink=event_sink)
               if give_tools
               else _direct_answer(messages, budget, trace, verbose, emit=emit, model=model))
        state.last_result = out["text"]
        state.last_verdict = "failed" if out["stopped_by"] in (
            "loop_detected", "loop_replan", "loop_pause", "error"
        ) else "success"
        state.finished_hint = out["stopped_by"]
        if out.get("stopped_by") in ("approval_required", "unknown_operation_result"):
            state.ask = out.get("ask")
        return out

    step = state.pending_steps()[0]
    ledger_adapter = getattr(state, "ledger_adapter", None)
    if run_controller is not None and (
        ledger_adapter is None
        or ledger_adapter.run_id != run_controller.state.run_id
        or not any(item.id == step.id for item in ledger_adapter.controller.ledger.steps)
    ):
        ledger_adapter = _reset_task_ledger_adapter(
            state, run_id=run_controller.state.run_id
        )
    if ledger_adapter is not None:
        current_ledger_step = next(
            item for item in ledger_adapter.controller.ledger.steps if item.id == step.id
        )
        if current_ledger_step.status == "pending":
            ledger_adapter.controller.start_step(step.id)
            ledger_adapter.sync_to_runtime()
    parts = [f"总目标：{state.goal}", f"当前这一步：{step.goal}"]
    if step.acceptance_criteria:
        parts.append("本步验收标准（必须在事实、证据或结果中直接满足）：" +
                     "；".join(step.acceptance_criteria))
    if step.unresolved:
        parts.append("本步已有未解决项：" + "；".join(step.unresolved[:6]))
    if config.STEP_CONTEXT == "carry":
        carried = _carried_context(state.plan, step.id)
        if carried:
            parts.append("前面几步已经拿到的信息（仅供参考，不要重复去查）：\n" + carried)
    parts.append("只完成当前这一步，不要顺手做别的事。")

    messages = _build_prompt_messages(
        state, budget, history=history, skill=skill, expert=expert,
        step_state="\n\n".join(parts[1:]),
    )
    step_max_rounds = expert.max_turns if (expert and expert.max_turns) else config.STEP_ROUNDS
    before = len(trace)
    out = _drive(messages, budget, trace, step_max_rounds, verbose,
                 tag=f"step{step.id}", emit=emit, skill=effective_skill_filter,
                 model=model, connectors=connectors,
                 context_packs=state.context_packs, run_controller=run_controller,
                 checkpoint_callback=checkpoint_callback,
                 operation_ledger=operation_ledger, tool_runtime=tool_runtime,
                 approved_action=approved_action, approval_id=approval_id, step=step,
                 ledger_adapter=ledger_adapter, run_guard=run_guard,
                 lease_owner=lease_owner, event_sink=event_sink)
    tool_calls = sum(1 for t in trace[before:] if t.get("action") == "tool")
    step_result = (out["text"] or "").strip()[:STEP_RESULT_CHARS]
    missing_criteria = _missing_acceptance_criteria(step, result=step_result)
    failed = (out["stopped_by"] in (
        "loop_detected", "loop_replan", "loop_pause", "error"
    )) or not step_result or bool(missing_criteria)
    final_status = "blocked" if missing_criteria and not out["stopped_by"] == "error" else (
        "failed" if failed else "done"
    )
    if ledger_adapter is not None:
        ledger_adapter.record_step(
            step.id,
            status=final_status,
            summary=step_result,
            unresolved=missing_criteria,
            tool_calls=tool_calls,
        )
    else:
        step.tool_calls = tool_calls
        step.result = step_result
        if missing_criteria:
            _append_unique(step.unresolved, missing_criteria)
        step.status = final_status
    state.last_verdict = "failed" if failed else "success"
    if out.get("stopped_by") in ("approval_required", "unknown_operation_result"):
        state.ask = out.get("ask")

    trace.append({"round": step.id, "action": "step", "status": final_status,
                  "args": {"goal": step.goal}, "result_preview": _brief(step_result, 80)})
    if verbose:
        print(f"        第 {step.id} 步 {'✓' if not failed else '✗'} {_brief(step_result, 60)}")
    return out


def _direct_answer(messages, budget, trace, verbose=False, emit=None, model=None):
    """direct 档：不带工具清单，模型物理上不可能调工具。"""
    on_delta = (lambda chunk: emit({"type": "delta", "text": chunk})) if emit else None
    try:
        turn = model_client.chat(messages, on_delta=on_delta, **_model_kwargs(model))
    except model_client.ModelError as err:
        return {"text": f"[回答失败] {err}", "rounds": 1, "stopped_by": "error"}
    _record_model_call(trace, turn, stage="direct", round_no=1, emit=emit)
    budget.spend(turn["tokens"], stage="direct")
    trace.append({"round": 1, "action": "answer", "seconds": turn["seconds"], "mode": "direct"})
    if verbose:
        print(f"        直接作答（{turn['seconds']}s，未调用工具）")
    return {"text": turn["text"] or "", "rounds": 1, "stopped_by": "done"}


def _reflect(state, budget, trace, verbose=False, emit=None, model=None):
    """REFLECT 动作：回头看一眼够不够。

    返回 ReflectionVerdict。enough 为 None 表示"没听清"（解析失败），
    这时第 3 层会接手。
    """
    prompt = REFLECT_PROMPT.format(goal=state.goal, done=state.brief_progress(200))
    messages = [{"role": "user", "content": prompt}]
    _record_prompt_pack(state, budget, messages, "reflect")
    try:
        turn = model_client.chat(messages, **_model_kwargs(model))
    except model_client.ModelError as err:
        return ReflectionVerdict(
            enough=True, reason="反思不可用，按已完成处理", next_action="finish",
        )
    _record_model_call(trace, turn, stage="reflect", emit=emit)
    budget.spend(turn["tokens"], stage="reflect")

    verdict = _reflection_verdict_from_data(_parse_json_object(turn["text"]))

    # 把结论挂到步骤上，避免下一步重复反思；缺口和错误必须进入持久化状态，
    # 否则下一次 Replan 只能看到一句自由文本，无法过滤失败路径。
    # 中途反思（因某步失败触发）只标记失败的步骤，成功的留着收尾反思再覆盖；
    # 收尾反思则覆盖所有还没标记过的步骤。
    scope = getattr(state, "reflection_scope", "final")
    ledger_adapter = getattr(state, "ledger_adapter", None)
    for s in state.plan:
        if s.status == "pending" or s.reflection:
            continue
        if scope == "step" and s.status not in ("failed", "blocked"):
            continue
        if ledger_adapter is not None:
            ledger_adapter.record_step(
                s.id,
                status=s.status,
                reflection=verdict.reason,
                unresolved=verdict.missing,
                errors=verdict.errors,
                evidence=verdict.evidence,
            )
        else:
            s.reflection = verdict.reason
            _append_unique(s.unresolved, verdict.missing)
            _append_unique(s.errors, verdict.errors)
            _append_unique(s.evidence, verdict.evidence)

    state.reflected_final = scope == "final"
    state.last_reflection = verdict
    if emit:
        emit({"type": "reflect",
              "verdict": {True: "enough", False: "not_enough", None: "unclear"}[verdict.enough],
              "reason": verdict.reason or "；".join(verdict.missing)})
    trace.append({"round": 0, "action": "reflect",
                  "status": {True: "enough", False: "not_enough", None: "unclear"}[verdict.enough],
                  "result_preview": _brief(verdict.reason or "；".join(verdict.missing), 80)})
    if verbose:
        label = {True: "够了", False: "还不够", None: "没说清"}[verdict.enough]
        print(f"        [反思] {label}：{_brief(verdict.reason or '；'.join(verdict.missing), 60)}")
    return verdict


def _replan(state, budget, trace, verbose=False, emit=None, model=None):
    """REPLAN 动作：只补没做的部分，不重复已完成步骤。"""
    verdict = _reflection_verdict_from_data(getattr(state, "last_reflection", None))
    missing_text = "；".join(verdict.missing)
    done_lines = []
    for s in state.plan:
        details = [f"{s.id}. {s.goal}（{s.status}）"]
        if s.errors:
            details.append("错误：" + "；".join(s.errors[:3]))
        if s.unresolved:
            details.append("未解决：" + "；".join(s.unresolved[:4]))
        done_lines.append(" | ".join(details))
    prompt = REPLAN_PROMPT.format(
        max_steps=config.MAX_STEPS, goal=state.goal, done="\n".join(done_lines),
        missing=missing_text or "（反思没说清楚，请自己判断还差什么）",
    )
    messages = [{"role": "user", "content": prompt}]
    _record_prompt_pack(state, budget, messages, "replan")
    try:
        turn = model_client.chat(messages, **_model_kwargs(model))
    except model_client.ModelError as err:
        if verbose:
            print(f"        [重规划] 调用失败：{err}")
        return False
    _record_model_call(trace, turn, stage="replan", emit=emit)
    budget.spend(turn["tokens"], stage="replan")

    specs = _step_specs_from_json(_parse_json_object(turn["text"]), config.MAX_STEPS)
    if not specs:
        return False

    def normalized_goal(goal):
        value = str(goal or "").casefold()
        value = re.sub(r"(再次|重新|重复|再读|再查|继续|尝试|换一种方式)", "", value)
        return re.sub(r"[\s，。！？、；：,.!?;:]+", "", value)

    # 失败/阻塞路径同样是约束：相同目标换一层措辞仍然不算新计划。
    existing = {normalized_goal(s.goal) for s in state.plan}
    unique_goals = []
    seen = set(existing)
    unique_specs = []
    for spec in specs:
        goal = spec["goal"]
        key = normalized_goal(goal)
        if not key or key in seen:
            continue
        seen.add(key)
        unique_specs.append(spec)
    if not unique_specs:
        return False

    offset = max(s.id for s in state.plan)
    new_version = state.replan_count + 2
    new_steps = [
        Step(
            id=offset + i,
            goal=spec["goal"].strip(),
            acceptance_criteria=spec["acceptance_criteria"],
            plan_version=new_version,
        )
        for i, spec in enumerate(unique_specs, 1)
    ]
    state.plan.extend(new_steps)
    _reset_task_ledger_adapter(
        state,
        run_id=getattr(getattr(state, "ledger_adapter", None), "run_id", ""),
    )
    state.replan_count += 1
    state.reflected_final = False      # 新步骤还没跑，后面要重新收尾反思
    state.last_reflection = None       # 清掉旧结论，否则会立刻又判一次 REPLAN
    if emit:
        emit({"type": "replan", "steps": [s.goal for s in new_steps]})
    trace.append({"round": 0, "action": "replan", "status": "ok",
                  "result_preview": " | ".join(s.goal for s in new_steps)[:200]})
    if verbose:
        print("        [重规划] 补 {} 步：{}".format(
            len(new_steps), " → ".join(_brief(s.goal, 18) for s in new_steps)))
    return True


def _summarize(state, budget, trace, verbose=False, emit=None, model=None, fallback_text=""):
    """FINISH 动作：把各步结果汇总成给用户的答案（不能省，否则暴露中间产物）。"""
    if not state.plan:
        return getattr(state, "last_result", None) or ""

    info_lines = []
    for s in state.plan:
        if s.status == "done" and s.result:
            info_lines.append(f"· {s.goal}\n  {_brief(s.result, STEP_RESULT_CHARS)}")
        elif s.status == "blocked" and s.result:
            # blocked = 有实际产出但验收标准未逐字满足；内容必须进入汇总，
            # 否则最后一步没过验收时，整轮已产出的答案会被替换成兜底文案。
            info_lines.append(f"· {s.goal}\n  {_brief(s.result, STEP_RESULT_CHARS)}")
        elif s.status == "failed":
            info_lines.append(f"· {s.goal}（这一步没做成）")

    if not info_lines:
        recovery = (fallback_text or "").strip() or (getattr(state, "last_result", "") or "").strip()
        if recovery:
            return recovery
        return "这一步都没查到内容，我没能回答这个问题。请换个说法或补充一点信息。"

    prompt = SUMMARIZE_PROMPT.format(goal=state.goal, info="\n".join(info_lines))
    messages = [{"role": "user", "content": prompt}]
    _record_prompt_pack(state, budget, messages, "summary")
    on_delta = (lambda chunk: emit({"type": "delta", "text": chunk})) if emit else None
    try:
        turn = model_client.chat(messages, on_delta=on_delta, **_model_kwargs(model))
        _record_model_call(trace, turn, stage="summary", emit=emit)
        budget.spend(turn["tokens"], stage="summary")
        return (turn["text"] or "").strip() or "\n".join(info_lines)
    except model_client.ModelError:
        return "\n".join(info_lines)


def _correct_answer_after_tool_failure(answer, trace, *, stopped_by=""):
    """Do not preserve a success claim when the final tool attempt failed."""
    if stopped_by in ("ask_user", "cancelled", "lease_lost", "checkpoint_conflict"):
        return answer
    attempted = [
        item for item in trace
        if item.get("action") == "tool" and item.get("status") != "approval_required"
    ]
    if not attempted or attempted[-1].get("ok") is not False:
        return answer
    tool_name = str(attempted[-1].get("tool") or "工具")
    return (
        f"本轮最后一次工具调用「{tool_name}」返回失败，未能确认任务已完成。"
        "请查看运行记录后重试。"
    )


# ---------- 块5：主循环 ----------


def _should_escalate(state, trace):
    """react 跑完，判断要不要升到 plan（判轻了就加码）。"""
    if getattr(state, "finished_hint", None) in ("max_rounds", "loop_detected"):
        return True
    failures = sum(1 for t in trace
                   if t.get("action") == "tool" and "工具执行失败" in (t.get("result_preview") or ""))
    return failures >= 2


def _run_impl(
    user_text, history=None, resume_answer=None, verbose=True, emit=None, skill=None,
    session_id="", resume_run_id=None, owner_id="",
    tool_policy=None, history_summary=None, run_id_override=None,
    effect_recovery: EffectRecoveryRegistry | None = None, expert=None,
):
    """跑一轮完整的 Agent 循环。

    history        ：跨请求的对话历史（组件④给）。会回放进模型上下文
                     （最近 HISTORY_REPLAY_ROUNDS 轮，旧的丢），模型记得之前聊过什么
    resume_answer  ：上一轮 ASK_USER 的用户回复。传了就不再重复问，直接把它拼进目标。
    emit           ：可选的事件回调（流式输出用）。每有调度决策/工具调用/答案增量
                     就调一次 emit(event_dict)；不传则行为与原来完全一致。
    skill          ：技能 id（见 tools.SKILLS）。决定模型能看到哪些工具和技能提示词。

    返回结构保持向下兼容，main.py / session_store / tracer 都不用改。
    plan 保留旧步骤视图；plan_steps 提供结构化步骤；reflections 提供
    可 JSON 序列化的结构化反思结论；context_packs 提供分段估算与压缩报告。
    """
    started = time.time()
    # 把 expert id 解析成 manifest；None 或解析不到都回退默认人设（SYSTEM_PROMPT）。
    expert_manifest = expert_store.resolve_expert(expert)
    # 专家的模型档位覆盖：(model_name, model_url)；专家未指定任一项时为 None，
    # 由 _model_kwargs 展开成空 dict → 回落全局 config（行为与无专家时完全一致）。
    model_override = (
        (expert_manifest.model_name, expert_manifest.model_url)
        if expert_manifest else None
    )
    saved_run = checkpoint_store.load_checkpoint(resume_run_id) if resume_run_id else None
    if resume_run_id and saved_run is None:
        raise checkpoint_store.CheckpointError(f"没有找到运行 {resume_run_id} 的 checkpoint")
    if saved_run is not None and saved_run.status not in ("paused", "running"):
        raise checkpoint_store.CheckpointError(
            f"运行 {resume_run_id} 当前状态为 {saved_run.status}，不能恢复"
        )
    if (
        saved_run is not None and session_id and saved_run.session_id
        and saved_run.session_id != session_id
    ):
        raise checkpoint_store.CheckpointError("checkpoint 不属于当前会话")
    trace_id = "t" + datetime.now().strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:4]
    run_id = (
        saved_run.run_id
        if saved_run is not None
        else (run_id_override or "r" + uuid.uuid4().hex)
    )
    event_sink = EventSink(run_id=run_id, trace_id=trace_id, emit=emit)
    # Wave 5：清空 RAG 检索累积，保证本运行只统计自己的检索（rag 是进程内单例）。
    try:
        tools.rag.get_default_service().reset_retrieval_log()
    except Exception:
        pass
    event_sink.emit("run_started", question=user_text)
    emit_event = event_sink.accept_legacy
    lease_owner_id = trace_id
    lease_acquired = False
    lease_guard = None

    # 专家可收紧 token 预算（budget_tokens）；未指定则用全局 MAX_TOKENS_BUDGET。
    budget = (
        Budget(token_budget=expert_manifest.budget_tokens)
        if (expert_manifest and expert_manifest.budget_tokens) else Budget()
    )
    runtime_context = build_run_context(
        user_text,
        session_id=session_id,
        owner=owner_id,
        workspace=str(tools.get_work_dir().resolve()),
        token_budget=budget.token_budget,
        seconds_budget=int(budget.seconds_budget or 0),
        budget=budget,
    )
    trace = []
    effective_tool_policy = tool_policy or getattr(config, "TOOL_RUNTIME_POLICY", "legacy")
    runtime = ToolRuntime(
        policy=effective_tool_policy,
        max_retries=getattr(config, "TOOL_RETRY_BUDGET", 2),
    )

    lessons = reflexion.recall(user_text) if config.REFLEXION_ON else []
    lessons_text = reflexion.format_for_prompt(lessons)
    if verbose and lessons:
        print(f"[经验本] 翻到 {len(lessons)} 条历史教训，已塞进计划提示词")

    goal = saved_run.goal if saved_run is not None else user_text
    resumed_input_kind = saved_run.pending_input_kind if saved_run is not None else None
    if resume_answer:
        goal = f"{goal}（用户补充：{resume_answer}）"

    mode_decision = saved_run.mode_decision if saved_run is not None else _choose_mode_decision(user_text)
    runtime_context.mode = mode_decision.mode
    state = _agent_state_from_run_state(saved_run) if saved_run is not None else AgentState(
        goal=goal, mode=mode_decision.mode
    )
    state.goal = goal
    if config.SUMMARY_MODEL_ON and state.summary_generator is None:
        # Phase 98：真实模型只重写摘要正文；版本/游标/质量门/回退照旧。
        # builder 参数与 _build_prompt_messages 里的确定性路径保持同一口径。
        state.summary_generator = ModelSummaryGenerator(
            RollingSummaryBuilder(
                recent_messages=max(2, config.HISTORY_REPLAY_ROUNDS * 2),
                trigger_tokens=max(1, _context_policy().input_budget // 4),
            ),
            on_usage=lambda tokens: budget.spend(int(tokens or 0), stage="summary_model"),
        )
    history_summary_base_version = int(
        (history_summary or {}).get("version") or 0
    ) if isinstance(history_summary, dict) else 0
    state.history_summary = history_summary
    project_scope_id = tools.get_work_dir().resolve().as_posix().casefold()
    try:
        state.memory_items = _recall_memories(
            owner_id, session_id, goal, project_scope_id=project_scope_id,
        )
    except memory_store.MemoryError as err:
        state.memory_items = []
        if verbose:
            print(f"[长期记忆] 本轮检索失败，继续使用当前上下文：{err}")
    if resume_answer:
        state.ask = None
    durable_state = saved_run or RunState(
        run_id=run_id,
        session_id=session_id,
        task_id=f"task-{run_id}",
        turn_id=1,
        goal=goal,
        core_intent={
            "goal": goal,
            "constraints": [],
            "success_criteria": ["完成用户请求并返回可验证结果"],
        },
        mode_decision=mode_decision,
    )
    if saved_run is not None:
        durable_state.turn_id += 1
    if resume_answer and resumed_input_kind == "target_file":
        durable_state.target_file = _target_file_from_answer(resume_answer)
    elif resume_answer and resumed_input_kind == "edit_instruction":
        durable_state.edit_instruction = str(resume_answer).strip() or None
    if session_id and not durable_state.session_id:
        durable_state.session_id = session_id
    run_controller = RunStateController(
        durable_state,
        on_phase_change=lambda payload: event_sink.emit("phase_changed", **payload),
    )
    # strict 审批即使由纯 Python 调用方启动，也必须能跨请求恢复；API 场景通常
    # 已有 session_id，匿名 legacy 路径仍保持原来的不落 checkpoint 行为。
    checkpoint_enabled = bool(
        durable_state.session_id or resume_run_id or effective_tool_policy == "strict"
    )
    checkpoint_persisted_version = saved_run.state_version if saved_run is not None else None
    ledger_event_cursor = None
    checkpoint_conflict = None
    cancel_requested_reason = None
    if checkpoint_enabled:
        existing_ledger_events = checkpoint_store.load_task_ledger_events(run_id)
        if existing_ledger_events:
            ledger_event_cursor = existing_ledger_events[-1].event_id
        checkpoint_store.acquire_lease(run_id, lease_owner_id, ttl_seconds=60)
        lease_acquired = True
        lease_guard = checkpoint_store.LeaseGuard(
            run_id, lease_owner_id, ttl_seconds=60,
        ).start()
        _register_lease_guard(lease_guard)
    approved_action = None
    approval_denied = False
    if saved_run is not None:
        run_controller.resume()
        pending_approval_action = saved_run.pending_action if saved_run.pending_approval_id else None
        if pending_approval_action is not None:
            if saved_run.pending_approval_operation_id != pending_approval_action.operation_id:
                raise checkpoint_store.CheckpointError("审批 checkpoint 的 operation_id 不一致")
            if saved_run.pending_approval_fingerprint != action_fingerprint(pending_approval_action):
                raise checkpoint_store.CheckpointError("审批 checkpoint 的动作指纹不一致，不能复用批准")
            approval_answer = _confirms_tool_approval(resume_answer) if resume_answer else None
            if approval_answer is True:
                run_controller.clear_pending_approval()
                approved_action = pending_approval_action
                state.ask = None
                resumed_input_kind = None
                resume_answer = None
            elif approval_answer is False:
                run_controller.clear_pending_approval()
                run_controller.record_observation(ToolObservation(
                    action_id=pending_approval_action.id,
                    operation_id=pending_approval_action.operation_id,
                    tool=pending_approval_action.name,
                    ok=False,
                    content="[审批拒绝] 用户拒绝执行该工具操作。",
                    summary="用户拒绝执行",
                    error_kind="approval_denied",
                    error=ToolError(
                        category="approval", code="approval_denied",
                        outcome="not_started", safe_message="用户拒绝执行该工具操作。",
                    ),
                    effect_status="failed",
                ))
                state.ask = None
                state.last_result = "已取消执行：用户拒绝了这次工具操作。"
                state.finished = True
                approval_denied = True
                resume_answer = None
            else:
                state.ask = {
                    "question": saved_run.pending_user_question or (
                        f"即将调用 {pending_approval_action.name}，请回复“允许执行”或“拒绝执行”。"
                    ),
                    "trigger": "tool_approval",
                    "input_kind": "tool_approval",
                }

        pending_effect = None if pending_approval_action is not None else saved_run.pending_action or next(
            (item for item in saved_run.pending_tools if item.risk == "high"), None
        )
        if pending_effect is not None:
            operation_record = checkpoint_store.load_operation(
                pending_effect.operation_id, run_id=durable_state.run_id
            )
            stored_observation = operation_record.get("observation") if operation_record else None
            known_observation = None
            if stored_observation is not None and (
                operation_record.get("status") == "succeeded"
                or (operation_record.get("status") == "failed" and not stored_observation.retryable)
            ):
                known_observation = stored_observation
            if known_observation is not None and operation_record.get("status") != "unknown":
                run_controller.record_observation(known_observation)
                state.ask = None
                resumed_input_kind = None
            elif stored_observation is not None and stored_observation.retryable:
                # 失败结果明确允许重试：移除上次 pending 尝试，保留稳定
                # operation_id，下一次模型动作可以重新登记 started。
                run_controller.resolve_pending_effect(pending_effect.id, succeeded=False)
                state.ask = None
                resumed_input_kind = None
            elif resumed_input_kind == "operation_confirmation" and resume_answer:
                confirmed = _confirms_external_effect(resume_answer)
                if confirmed is True:
                    run_controller.resolve_pending_effect(pending_effect.id, succeeded=True)
                elif confirmed is False:
                    run_controller.resolve_pending_effect(pending_effect.id, succeeded=False)
                else:
                    state.ask = {
                        "question": (
                            f"操作 {pending_effect.operation_id} 的结果仍不确定。"
                            "请明确回复“已完成”或“未完成”。"
                        ),
                        "trigger": "unknown_operation_result",
                        "input_kind": "operation_confirmation",
                    }
                    resume_answer = None
                    resume_answer = None
            elif effect_recovery is not None:
                query_result = effect_recovery.query(pending_effect)
                recovered_observation = (
                    _observation_from_effect_query(pending_effect, query_result)
                    if query_result is not None else None
                )
                if recovered_observation is not None:
                    checkpoint_store.record_operation_observation(
                        durable_state.run_id, recovered_observation,
                        lease_owner=lease_owner_id if lease_acquired else None,
                    )
                    if recovered_observation.retryable:
                        run_controller.resolve_pending_effect(
                            pending_effect.id, succeeded=False,
                        )
                    else:
                        run_controller.record_observation(recovered_observation)
                    state.ask = None
                    resumed_input_kind = None
            elif not resume_answer:
                state.ask = {
                    "question": (
                        f"上次操作 {pending_effect.operation_id}（{pending_effect.name}）"
                        "可能已经产生外部修改。请确认回复“已完成”或“未完成”，我不会直接重复执行。"
                    ),
                    "trigger": "unknown_operation_result",
                    "input_kind": "operation_confirmation",
                }

    def persist_checkpoint(strict=False, *, force=False):
        nonlocal checkpoint_persisted_version, ledger_event_cursor
        nonlocal durable_state, checkpoint_conflict, cancel_requested_reason
        if not checkpoint_enabled:
            return True
        if not force:
            control = checkpoint_store.load_run_control(run_id)
            if control["cancel_requested"]:
                cancel_requested_reason = control["cancel_reason"] or "user_requested"
                state.finished = True
                return False
        if lease_guard is not None:
            try:
                lease_guard.pulse()
            except checkpoint_store.LeaseLostError as err:
                checkpoint_conflict = {
                    "kind": "lease_lost",
                    "run_id": err.run_id,
                    "owner_id": err.owner_id,
                }
                trace.append({
                    "round": 0,
                    "action": "lease",
                    "status": "lost",
                    "result_preview": _brief(err, 120),
                })
                state.finished = True
                if strict:
                    raise
                return False
        _sync_run_state(durable_state, state, budget)
        # 每次 checkpoint 前从当前兼容运行时状态生成账本，保持 Agent Loop
        # 的旧 Step 视图和 Task Ledger 的显式快照一致。
        ledger_controller = TaskLedgerController.from_run_state(
            durable_state, prefer_embedded=False
        )
        ledger_controller.apply_to_run_state(durable_state)
        local_state = durable_state.model_copy(deep=True)
        conflict_attempts = 0
        while True:
            try:
                try:
                    checkpoint_store.save_checkpoint(
                        durable_state,
                        expected_state_version=checkpoint_persisted_version,
                        lease_owner=lease_owner_id,
                    )
                except TypeError as err:
                    # 旧测试/扩展替身可能仍使用 Phase 23 的函数签名；
                    # 真实 checkpoint_store 已支持 lease_owner，不能因替身参数落后而
                    # 改变生产写入 fence。
                    if "lease_owner" not in str(err):
                        raise
                    checkpoint_store.save_checkpoint(
                        durable_state,
                        expected_state_version=checkpoint_persisted_version,
                    )
                checkpoint_persisted_version = durable_state.state_version
                break
            except checkpoint_store.LeaseLostError as err:
                checkpoint_conflict = {
                    "kind": "lease_lost",
                    "run_id": err.run_id,
                    "owner_id": err.owner_id,
                }
                trace.append({
                    "round": 0,
                    "action": "lease",
                    "status": "lost",
                    "result_preview": _brief(err, 120),
                })
                state.finished = True
                if strict:
                    raise
                return False
            except checkpoint_store.CheckpointConflictError as err:
                conflict_attempts += 1
                latest = checkpoint_store.load_checkpoint(run_id)
                if (
                    latest is None
                    or conflict_attempts > 2
                    or latest.phase in ("DONE", "ERROR")
                    or latest.status in ("completed", "failed")
                ):
                    if latest is not None:
                        durable_state = latest
                        state.plan = [
                            Step.from_plan_step(step) for step in latest.steps
                        ]
                    checkpoint_conflict = {
                        "expected_state_version": err.expected_state_version,
                        "actual_state_version": err.actual_state_version,
                        "reloaded_state_version": (
                            latest.state_version if latest is not None else None
                        ),
                        "attempts": conflict_attempts,
                    }
                    trace.append({
                        "round": 0,
                        "action": "checkpoint",
                        "status": "conflict_unresolved",
                        "result_preview": _brief(err, 120),
                    })
                    state.finished = True
                    if strict:
                        raise
                    return False
                active_phase = run_controller.state.phase
                ledger_controller = TaskLedgerController.recompute_after_conflict(
                    latest, local_state
                )
                durable_state = latest.model_copy(deep=True)
                ledger_controller.apply_to_run_state(durable_state)
                if active_phase in ("PLANNING", "EXECUTING", "CHECKING"):
                    durable_state.phase = active_phase
                    durable_state.status = "running"
                    durable_state.pause_reason = ""
                    durable_state.pending_user_question = None
                    durable_state.pending_input_kind = None
                run_controller.state = durable_state
                durable_state.action_ids_completed = list(dict.fromkeys(
                    [*latest.action_ids_completed, *local_state.action_ids_completed]
                ))
                durable_state.pending_tools = [
                    *latest.pending_tools,
                    *[
                        action for action in local_state.pending_tools
                        if action.id not in {item.id for item in latest.pending_tools}
                    ],
                ]
                if durable_state.pending_action is None:
                    durable_state.pending_action = local_state.pending_action
                if durable_state.last_observation is None:
                    durable_state.last_observation = local_state.last_observation
                durable_state.context_snapshot = {
                    **latest.context_snapshot, **local_state.context_snapshot
                }
                durable_state.state_version = latest.state_version + 1
                state.plan = [Step.from_plan_step(step) for step in durable_state.steps]
                checkpoint_persisted_version = latest.state_version
                trace.append({
                    "round": 0, "action": "checkpoint", "status": "reloaded",
                    "result_preview": (
                        f"CAS 冲突后已重新加载 version={latest.state_version}，"
                        f"第 {conflict_attempts} 次重算"
                    ),
                })
            except checkpoint_store.CheckpointError as err:
                trace.append({
                    "round": 0, "action": "checkpoint", "status": "save_failed",
                    "result_preview": _brief(err, 120),
                })
                if strict:
                    raise
                return False
        for ledger_event in checkpoint_store.load_task_ledger_events(
            run_id, after_event_id=ledger_event_cursor
        ):
            event_sink.accept_task_ledger_event(ledger_event)
            ledger_event_cursor = ledger_event.event_id
        event_sink.emit("checkpoint_saved", status=durable_state.status)
        return True

    def ensure_run_active():
        if lease_guard is not None:
            lease_guard.pulse()
        if checkpoint_enabled:
            checkpoint_store.raise_if_cancelled(run_id)

    score = _plan_score(user_text)
    event_sink.emit("mode_decided", mode=state.mode, complexity=score)
    # Wave 5：发结构化 Skill 事件（覆盖 Skill 类别；Tool/Approval/Execution 已有对应事件）。
    _effective_skills = []
    if expert and getattr(expert, "skills", None):
        _effective_skills = list(expert.skills)
    elif skill:
        _effective_skills = [skill]
    for _sid in _effective_skills:
        _svc_item = tools.skill_table().get(_sid) or {}
        event_sink.emit("skill_invoked", skill_id=_sid, version=_svc_item.get("version", "1"))
    if verbose:
        print(f"[调度] 起步档位：{state.mode}（复杂度 {score}，阈值 {PLAN_THRESHOLD}）")

    # ASK_USER 的判定放在最前面：信息不全就别浪费后面的调用
    if saved_run is None and not resume_answer:
        state.ask = _needs_clarification(user_text, history)

    answer = ""
    last_execution_text = ""   # 最后一轮 EXECUTE 的实际产出；收口兜底时优先于固定文案
    stopped_by = "approval_denied" if approval_denied else "done"
    guard = 0
    max_actions = 4 + config.MAX_STEPS * 2 + config.MAX_REPLANS * 2   # 防兜底失效时无限循环

    while not state.finished and guard < max_actions:
        guard += 1
        try:
            ensure_run_active()
        except checkpoint_store.RunCancelledError as err:
            cancel_requested_reason = err.reason
            stopped_by = "cancelled"
            state.finished = True
            break
        except checkpoint_store.LeaseLostError as err:
            checkpoint_conflict = {
                "kind": "lease_lost",
                "run_id": err.run_id,
                "owner_id": err.owner_id,
            }
            trace.append({
                "round": 0,
                "action": "lease",
                "status": "lost",
                "result_preview": _brief(err, 120),
            })
            stopped_by = "lease_lost"
            state.finished = True
            break
        action, reason, layer = decide_action(state, budget, resume_answer)

        # 第 3 层：规则判不出来，才花一次模型调用
        if action is None:
            action, reason = _meta_llm(state, budget, trace, verbose, emit=emit_event,
                                       model=model_override)
            layer = LAYER_MODEL

        if verbose:
            print(f"  [{guard}] {action}（第 {layer} 层）—— {reason}")
        state.actions.append({"action": action, "reason": reason, "layer": layer})
        emit_event({"type": "action", "action": action, "reason": reason, "layer": layer})

        # ---------- 执行动作 ----------
        if action == A_ASK_USER:
            stopped_by = "ask_user"
            answer = state.ask["question"]
            emit_event({"type": "ask", "question": answer})
            run_controller.pause(
                answer, pending_user_question=answer,
                pending_input_kind=state.ask.get("input_kind"),
            )
            persist_checkpoint()
            break

        if action == A_PLAN:
            plan_status = _make_plan(
                state, lessons_text, budget, trace, verbose, emit=emit_event,
                model=model_override,
            )
            _reset_task_ledger_adapter(state, run_id=run_id)
            if plan_status == "ok":
                emit_event({"type": "plan", "steps": [s.goal for s in state.plan]})
            if plan_status != "ok" and verbose:
                print(f"        计划降级：{plan_status}（等价于按 ReAct 跑）")

        elif action == A_EXECUTE:
            execution_out = _execute(
                state, budget, trace, verbose, emit=emit_event, skill=skill, history=history,
                model=model_override,
                run_controller=run_controller, checkpoint_callback=persist_checkpoint,
                operation_ledger=checkpoint_enabled,
                tool_runtime=runtime, approved_action=approved_action,
                run_guard=ensure_run_active, lease_owner=lease_owner_id,
                expert=expert_manifest, event_sink=event_sink,
            )
            approved_action = None
            if execution_out is not None and (execution_out.get("text") or "").strip():
                last_execution_text = execution_out["text"]
            if execution_out is not None and execution_out.get("stopped_by") in (
                "approval_required", "unknown_operation_result"
            ):
                stopped_by = "ask_user"
                state.ask = execution_out.get("ask") or state.ask
                answer = (state.ask or {}).get("question") or execution_out.get("text", "")
                emit_event({"type": "ask", "question": answer})
                run_controller.pause(
                    answer,
                    pending_user_question=answer,
                    pending_input_kind=(state.ask or {}).get("input_kind"),
                )
                persist_checkpoint()
                break
            if execution_out is not None and execution_out.get("stopped_by") in (
                "cancelled", "lease_lost"
            ):
                stopped_by = execution_out["stopped_by"]
                if stopped_by == "cancelled":
                    cancel_requested_reason = (
                        checkpoint_store.load_run_control(run_id)["cancel_reason"]
                        or "user_requested"
                    )
                state.finished = True
                break
            if (
                execution_out is not None
                and not state.plan
                and execution_out.get("stopped_by") in (
                    "loop_detected", "loop_replan", "loop_pause", "error"
                )
            ):
                stopped_by = execution_out["stopped_by"]
            # 恢复答案只负责解除进入本轮时的旧问题。执行器产生的新问题必须在
            # 下一次调度中生效，不能继续被同一份 resume_answer 屏蔽。
            resume_answer = None
            if (
                resumed_input_kind == "target_file"
                and durable_state.edit_instruction is None
                and durable_state.last_observation is not None
                and durable_state.last_observation.tool == "read_file"
                and durable_state.last_observation.ok
            ):
                target = durable_state.target_file or "这个文件"
                state.ask = {
                    "question": f"已经找到并读取 {target}。具体要怎么修改？",
                    "trigger": "missing_edit_instruction",
                    "input_kind": "edit_instruction",
                }
            # 加码：react 没跑通 → 切成 plan 模式重新走
            if state.mode == "react" and not state.plan and _should_escalate(state, trace) \
                    and not budget.reason():
                if verbose:
                    print("        [加码] ReAct 没跑通 → 升到 Plan")
                state.mode = "plan"
                state.reflected_final = False
                state.last_verdict = None      # 清空，否则下一轮会直接收口，加码就白加了
            # direct 答得没把握 → 升到 react
            elif state.mode == "direct" and _looks_uncertain(state.last_result) \
                    and not budget.reason():
                if verbose:
                    print("        [加码] 直接答没把握 → 升到 ReAct")
                state.mode = "react"
                state.last_verdict = None

        elif action == A_REFLECT:
            _reflect(state, budget, trace, verbose, emit=emit_event, model=model_override)
            # 结论不在这里消费：下一轮 decide_action 会读 state.last_reflection
            # 来决定 REPLAN / FINISH / 交给第 3 层。这样"谁决定"只在一个地方。

        elif action == A_REPLAN:
            if not _replan(state, budget, trace, verbose, emit=emit_event,
                           model=model_override):
                stopped_by = "replan_empty"
                state.finished = True

        elif action == A_FINISH:
            state.finished = True
            if budget.remaining_ratio() < BUDGET_FINISH_RATIO:
                stopped_by = "budget_guard"

        if not state.finished:
            if persist_checkpoint() is False:
                if cancel_requested_reason:
                    stopped_by = "cancelled"
                elif checkpoint_conflict is not None:
                    stopped_by = "lease_lost" if checkpoint_conflict.get("kind") == "lease_lost" else "checkpoint_conflict"
                state.finished = True

    if guard >= max_actions and not state.finished:
        stopped_by = "action_guard"
        state.finished = True

    if checkpoint_conflict is not None and checkpoint_conflict.get("kind") != "lease_lost":
        stopped_by = "checkpoint_conflict"

    # 模型调用可能在返回结果前跨过时间/token 边界；此时动作层可能已经
    # 正常完成，但运行仍应以预算保护收口，而不是误报为普通 done。
    if stopped_by == "done" and budget.reason() in ("token_budget", "time_budget"):
        stopped_by = "budget_guard"

    # ---------- 收口输出 ----------
    if checkpoint_conflict is not None:
        if checkpoint_conflict.get("kind") == "lease_lost":
            answer = (
                "当前运行租约已失效，本轮已停止，"
                "没有继续写入旧 worker 的状态；请从最新运行状态继续。"
            )
        else:
            answer = (
                "运行状态在保存期间发生并发冲突，本轮已停止，"
                "没有用旧状态覆盖最新 checkpoint；请从最新运行状态继续。"
            )
    elif stopped_by == "cancelled":
        answer = f"运行已取消：{cancel_requested_reason or 'user_requested'}。"
    elif stopped_by != "ask_user":
        answer = _summarize(state, budget, trace, verbose, emit=emit_event,
                            model=model_override, fallback_text=last_execution_text)
        if budget.reason() == "time_budget":
            answer = errors.MSG_TIME_BUDGET.format(seconds=config.MAX_SECONDS) + "\n\n" + answer
        elif budget.reason() == "token_budget":
            answer = errors.MSG_TOKEN_BUDGET.format(tokens=budget.tokens) + "\n\n" + answer
    answer = _correct_answer_after_tool_failure(answer, trace, stopped_by=stopped_by)

    # ---------- 写经验本（Reflexion） ----------
    if config.REFLEXION_ON and state.plan:
        failed_steps = [s for s in state.plan if s.status == "failed"]
        if failed_steps:
            first = failed_steps[0]
            reflexion.save(
                user_text,
                f"目标「{_brief(user_text, 30)}」失败步骤：{_brief(first.goal, 30)}；"
                f"原因：{_brief(first.reflection or first.result, 60)}",
                ok=False,
            )
        elif stopped_by == "done":
            reflexion.save(user_text, "拆法：" + " → ".join(_brief(s.goal, 18) for s in state.plan),
                           ok=True)

    last_reflection = getattr(state, "last_reflection", None)
    reflection_dict = (
        _reflection_verdict_from_data(last_reflection).to_dict()
        if last_reflection is not None else None
    )
    if stopped_by != "ask_user" and checkpoint_conflict is None:
        if stopped_by in (
            "error", "action_guard", "loop_detected", "loop_replan", "loop_pause",
            "cancelled",
            "checkpoint_conflict",
        ):
            run_controller.fail(stopped_by)
        else:
            run_controller.complete()
        persist_checkpoint(force=stopped_by == "cancelled")
    if checkpoint_conflict is None:
        _sync_run_state(durable_state, state, budget)
    if lease_guard is not None:
        lease_guard.stop()
    if lease_acquired:
        checkpoint_store.release_lease(run_id, lease_owner_id)
    outcome = {
        "answer": answer,
        "rounds": len([t for t in trace if t.get("action") == "tool"]) or 1,
        "stopped_by": stopped_by,
        "tool_trace": trace,
        "tokens": budget.tokens,
        "seconds": round(time.time() - started, 2),
        "trace_id": trace_id,
        "run_id": run_id,
        # ↓ 新增字段（老字段一个没动，main.py / session_store / tracer 不用改）
        "mode": state.mode,
        "mode_decision": mode_decision.to_dict(),
        "plan": [s.to_dict() for s in state.plan],
        "plan_steps": [s.to_plan_step().to_dict() for s in state.plan],
        "reflections": [reflection_dict] if reflection_dict else [],
        "replans": state.replan_count,
        "complexity": score,
        "actions": state.actions,          # 走过的动作序列，含用了第几层
        "ask": state.ask,                  # 非 None 表示在等用户补充信息
        "context_packs": list(state.context_packs),
        "history_summary": state.history_summary,
        "summary_quality": state.summary_quality,
        "history_summary_base_version": history_summary_base_version,
        "run_state": durable_state.to_dict(),
        "runtime_context": runtime_context.snapshot(),
        "checkpoint_conflict": checkpoint_conflict,
    }
    candidate_ids = []
    explicit_candidate_ids = []
    explicit_memory_already_active = False
    try:
        for item in memory_writer.extract(
            owner_id=owner_id, session_id=session_id, run_id=run_id,
            user_text=user_text, stopped_by=stopped_by,
            task_state=durable_state, tool_trace=trace,
        ):
            explicit_save = "explicit_save_request" in item.tags
            if memory_store.has_active(item):
                explicit_memory_already_active |= explicit_save
                continue
            candidate_id = memory_store.propose(item)
            candidate_ids.append(candidate_id)
            if explicit_save:
                explicit_candidate_ids.append(candidate_id)
    except memory_store.MemoryError as err:
        if verbose:
            print(f"[长期记忆] 候选保存失败：{err}")
    outcome["memory_candidate_ids"] = candidate_ids
    if memory_writer.is_explicit_save_request(user_text):
        if explicit_candidate_ids:
            memory_status = "记忆状态核验：已加入待审核记忆列表；审核通过后才会启用。"
        elif explicit_memory_already_active:
            memory_status = "记忆状态核验：该内容已存在于已保存记忆中，没有重复添加。"
        else:
            memory_status = "记忆状态核验：没有加入待审核列表，因此尚未保存。"
        answer = f"{answer.rstrip()}\n\n{memory_status}".strip()
        outcome["answer"] = answer
    finish_payload = {
        "stopped_by": stopped_by,
        "tokens": budget.tokens,
        "duration_seconds": outcome["seconds"],
    }
    if checkpoint_conflict is not None:
        finish_payload["checkpoint_conflict"] = checkpoint_conflict
    # Wave 5：扫描最终回答，给被实际引用的检索来源发 citation_emitted。
    if answer:
        _emit_citations(event_sink, answer)
    event_sink.emit("run_finished", **finish_payload)
    outcome["run_events"] = [event.to_dict() for event in event_sink.events()]
    return outcome


def run(
    user_text, history=None, resume_answer=None, verbose=True, emit=None, skill=None,
    session_id="", resume_run_id=None, owner_id="", tool_policy=None,
    history_summary=None, run_id_override=None, effect_recovery=None, expert=None,
):
    """在统一 worker 生命周期中运行 Agent，并回收租约 heartbeat。"""
    previous_guards = getattr(_lease_context, "guards", None)
    _lease_context.guards = []
    try:
        return _run_impl(
            user_text,
            history=history,
            resume_answer=resume_answer,
            verbose=verbose,
            emit=emit,
            skill=skill,
            session_id=session_id,
            resume_run_id=resume_run_id,
            owner_id=owner_id,
            tool_policy=tool_policy,
            history_summary=history_summary,
            run_id_override=run_id_override,
            effect_recovery=effect_recovery,
            expert=expert,
        )
    finally:
        for guard in reversed(_lease_context.guards):
            guard.stop()
        if previous_guards is None:
            del _lease_context.guards
        else:
            _lease_context.guards = previous_guards


if __name__ == "__main__":
    import sys

    question = sys.argv[1] if len(sys.argv) > 1 else "帮我看看笔记目录里都有哪些文件？"
    print("你的问题：", question)
    outcome = run(question)
    print("\n" + "=" * 50)
    print("最终回答：", outcome["answer"])
    print(f"（档位 {outcome['mode']} / {outcome['rounds']} 次工具调用 / "
          f"{outcome['seconds']} 秒 / {outcome['tokens']} tokens / "
          f"结束原因：{outcome['stopped_by']}）")
    print("动作序列：", " → ".join(a["action"] for a in outcome["actions"]))
    if outcome["plan"]:
        print("计划：")
        for s in outcome["plan"]:
            print(f"  {s['id']}. [{s['status']}] {s['goal']}")
