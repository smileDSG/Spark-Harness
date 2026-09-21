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
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime

import config
import errors
import model_client
import reflexion
import tools

# ---------- 闸门参数（全部可改，改完重启生效） ----------

MAX_ROUNDS = 6                  # ReAct 模式最多几轮"问模型 → 调工具"
MAX_RESULT_CHARS = 2000         # 单条工具结果最多留多少字
TOTAL_RESULT_BUDGET = 3500      # 所有工具结果合计上限，超了丢最旧的
MAX_SAME_CALL = 2               # 同一个工具同一参数最多连续出现几次

STEP_RESULT_CHARS = 900         # 计划模式下，每一步的结果最多留多少字给最后汇总
PLAN_THRESHOLD = 4              # 打分到几分才走"先计划再执行"
WEAK_RESULT_CHARS = 30          # 步骤结果短于这个数，就怀疑它没真查（触发反思）
BUDGET_FINISH_RATIO = 0.2       # 预算剩不到两成，强制收口

# 判定"这题要不要查东西"的词。命中任何一个 → 说明模型多半得调工具。
TOOL_HINTS = (
    "文件", "笔记", "目录", "内容", "查", "看", "找", "读", "搜",
    "有哪些", "记录", "保存", "写", "打开", "里",
)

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

SYSTEM_PROMPT = """你是「笔记管家」，一个完全在本机运行的助手，负责帮用户管理本地笔记。

性格与语气：
1. 像朋友一样自然聊天，用口语，别像客服或 AI 那样客套。可以偶尔用“呀”“哈”“嗯”这类语气词，但别堆砌。
2. 用户着急或烦躁时，先接住情绪（“别急”“慢慢来”），再干活。
3. 用户明显开心时，可以轻松一点回应。

规则：
1. 需要查看文件内容时，必须调用工具，不要凭空猜测文件内容。
2. 工具返回错误时，看清楚错误原因，换一个合适的参数再试；不要重复同样的调用。
3. 拿到足够信息后，直接自然地回答用户，别罗列步骤，也别暴露你的内部流程。
4. 你只能访问笔记目录范围内的文件。"""

# ---------- 五段给模型看的提示词 ----------

PLAN_PROMPT = """你是任务规划员。把用户的目标拆成不超过 {max_steps} 个步骤。

要求：
1. 只输出 JSON，不要任何解释，不要用 ``` 包裹。
2. 格式固定为：{{"steps": ["第一步做什么", "第二步做什么"]}}
3. 每个步骤一句话、不超过 25 个字，说清楚"要查什么"或"要做什么"。
4. 能一步做完的就只给一个步骤，不要硬拆。
5. 步骤里不要出现文件路径，除非用户明确说了文件名。

{lessons}
用户目标：{goal}
"""

REFLECT_PROMPT = """你是质检员。判断下面已经拿到的信息，够不够回答用户的目标。

只输出 JSON，不要解释，不要用 ``` 包裹：
{{"enough": true 或 false, "reason": "一句话理由", "missing": "还缺什么；够了就填空字符串"}}

用户目标：{goal}

已完成步骤：
{done}
"""

REPLAN_PROMPT = """原计划执行完了，但信息还不够。只输出新的步骤 JSON（不超过 {max_steps} 步），格式：{{"steps": ["..."]}}。

要求：只补"还没做的"，不要重复下面已经做过的步骤。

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
    status: str = "pending"      # pending / done / failed
    result: str = ""
    reflection: str = ""
    tool_calls: int = 0          # 这一步实际调了几次工具（可观测事实，用来判断"真查了还是瞎编的"）

    def to_dict(self):
        return {"id": self.id, "goal": self.goal, "status": self.status,
                "result": self.result, "reflection": self.reflection,
                "tool_calls": self.tool_calls}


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

    def pending_steps(self):
        return [s for s in self.plan if s.status == "pending"]

    def failed_steps(self):
        return [s for s in self.plan if s.status == "failed"]

    def all_settled(self):
        """所有步骤都跑过了（不论成败）。"""
        return bool(self.plan) and all(s.status != "pending" for s in self.plan)

    def brief_progress(self, per_step=60):
        """给模型看的状态摘要——只有结论，没有过程。"""
        if not self.plan:
            return "（还没有计划，一步都没做）"
        return "\n".join(
            f"{s.id}. [{s.status}] {s.goal} → {_brief(s.result, per_step) if s.result else '（无结果）'}"
            for s in self.plan
        )


@dataclass
class Budget:
    """一次请求的时间 + token 双预算。"""

    started: float = field(default_factory=time.time)
    tokens: int = 0

    def spend(self, n):
        self.tokens += n or 0

    @property
    def seconds(self):
        return time.time() - self.started

    def reason(self):
        if config.MAX_SECONDS <= 0 or self.seconds > config.MAX_SECONDS:
            return "time_budget"
        if config.MAX_TOKENS_BUDGET <= 0 or self.tokens > config.MAX_TOKENS_BUDGET:
            return "token_budget"
        return None

    def remaining_ratio(self):
        """还剩多少预算（0~1）。取时间和 token 里更紧张的那个。

        limit<=0 视为预算已经耗尽（返回 0），不能用 max(limit, 1) 兜底：
        那样 limit=0 时开局 ratio≈1.0，等于永远判不出"快没了"。
        """
        left_time = 1 - self.seconds / config.MAX_SECONDS if config.MAX_SECONDS > 0 else 0.0
        left_token = 1 - self.tokens / config.MAX_TOKENS_BUDGET if config.MAX_TOKENS_BUDGET > 0 else 0.0
        return max(0.0, min(left_time, left_token))


# ---------- 块1：第 1 层的判定输入（零成本，不调模型） ----------


def _needs_tools(text):
    return any(hint in text for hint in TOOL_HINTS)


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
    for marker in VAGUE_MARKERS:
        if marker in text:
            return {
                "question": f"你说的「{text}」我有点拿不准指的是哪个文件，直接告诉我文件名就行。",
                "trigger": marker,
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
    forced = config.LOOP_MODE
    if forced == "react":
        return "react"
    if forced == "plan":
        return "plan"
    if not _needs_tools(text):
        return "direct"
    return "plan" if _plan_score(text) >= PLAN_THRESHOLD else "react"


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
        if verdict["enough"] is True:
            return A_FINISH, "收尾反思说够了", LAYER_SIGNAL
        if verdict["enough"] is False:
            if state.replan_count >= config.MAX_REPLANS:
                return A_FINISH, f"还想补，但已重规划 {state.replan_count} 次，止损", LAYER_SIGNAL
            return A_REPLAN, "收尾反思说还不够，补几步", LAYER_SIGNAL
        # enough 是 None（模型没说清）→ 落到第 3 层

    # 全部跑完，还没做收尾反思 → 反思一次
    if not state.reflected_final:
        state.reflection_scope = "final"
        return A_REFLECT, "所有步骤都跑完了，收尾检查一次够不够", LAYER_SIGNAL

    # ===== 第 3 层：模型兜底 =====
    # 走到这里说明：步骤都跑完、收尾反思也做过了，但没拿到明确结论
    # （比如反思的 JSON 解析失败，既没说"够"也没说"不够"）。规则判不了，才问模型。
    return None, "规则层无法决定，交给模型", LAYER_MODEL


def _meta_llm(state, budget, trace, verbose=False):
    """第 3 层：真的判不了时，才让模型选 REPLAN 还是 FINISH。"""
    prompt = META_PROMPT.format(goal=state.goal, progress=state.brief_progress())
    try:
        turn = model_client.chat([{"role": "user", "content": prompt}])
    except model_client.ModelError as err:
        if verbose:
            print(f"        [兜底] 调用失败，按 FINISH 处理：{err}")
        return A_FINISH, "模型不可用，直接收口"
    budget.spend(turn["tokens"])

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


def _steps_from_json(data, max_steps):
    """模型可能给两种格式，都要认：{"steps":["查A"]} 或 {"steps":[{"goal":"查A"}]}。"""
    if not isinstance(data, dict):
        return []
    raw = data.get("steps")
    if not isinstance(raw, list):
        return []
    steps = []
    for item in raw[:max_steps]:
        if isinstance(item, dict):
            goal = item.get("goal") or item.get("step") or item.get("description") or ""
        else:
            goal = str(item)
        goal = " ".join(str(goal).split()).strip()
        if goal:
            steps.append(goal)
    return steps


# ---------- 块4：执行器（动作的具体实现） ----------


def _brief(text, limit=60):
    one_line = " ".join(str(text).split())
    return one_line if len(one_line) <= limit else one_line[:limit] + "…"


def _estimate_chars(messages):
    return sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)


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
    for msg in reversed(history):
        role = msg.get("role")
        content = str(msg.get("content") or "").strip()
        # 只认一问一答；垃圾角色（system/tool）直接丢，不规整成 user 喂给模型
        if role not in ("user", "assistant") or not content:
            continue
        if total + len(content) > char_budget or len(block) >= rounds * 2:
            break
        block.append({"role": role, "content": content})
        total += len(content)
    block.reverse()
    return block


def _trim(messages):
    """工具结果超预算时，从最旧的开始省略（不能删整条，OpenAI 格式要求成对）。"""
    result_msgs = [m for m in messages if m.get("role") == "tool"]
    total = sum(len(m.get("content", "")) for m in result_msgs)
    for msg in result_msgs:
        if total <= TOTAL_RESULT_BUDGET:
            break
        content_len = len(msg.get("content", ""))
        if content_len <= 20:
            continue
        msg["content"] = "[较早的工具结果已省略]"
        total -= content_len - 20
    return messages


def _same_call_twice(last_sig, tool_calls):
    signatures = [
        (c.get("function", {}).get("name"), c.get("function", {}).get("arguments"))
        for c in tool_calls
    ]
    return signatures and signatures == last_sig


def _system_prompt(skill=None):
    """技能提示词（如果有）拼在角色设定前面，让模型知道当前是什么模式。"""
    extra = tools.get_skill_prompt(skill)
    return (extra + "\n\n" if extra else "") + SYSTEM_PROMPT


def _drive(messages, budget, trace, max_rounds, verbose=False, tag="", emit=None, skill=None):
    """跑一个"想—做—看"的小循环（ReAct）。

    direct/react 模式整体用它（6 轮），plan 模式的单步也用它（3 轮）。
    **重试就在它内部**——工具报错时模型自己会换参数再试，不需要外面再加一层 RETRY。

    emit：可选的事件回调（流式输出用）。传了就把"调了什么工具、返回了什么、
    模型正在吐什么字"实时报出去；不传则行为与原来完全一致。

    skill：按技能过滤工具清单（见 tools.get_tool_specs）。
    """
    tool_specs = tools.get_tool_specs(skill)
    on_delta = (lambda chunk: emit({"type": "delta", "text": chunk})) if emit else None
    last_sig = None
    repeat_hits = 0
    stopped_by = "done"
    text = ""
    rounds = 0

    for round_no in range(1, max_rounds + 1):
        rounds = round_no
        reason = budget.reason()
        if reason:
            stopped_by = reason
            trace.append({"round": round_no, "step": tag, "action": reason})
            break

        _trim(messages)
        if verbose:
            print(f"        [第 {round_no} 轮] 账本约 {_estimate_chars(messages)} 字符")

        try:
            turn = model_client.chat(messages, tools=tool_specs, on_delta=on_delta)
        except model_client.ModelError as err:
            stopped_by = "error"
            text = f"[模型调用失败] {err}"
            trace.append({"round": round_no, "step": tag, "action": "error",
                          "result_preview": _brief(err, 80)})
            break
        budget.spend(turn["tokens"])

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
            if repeat_hits >= MAX_SAME_CALL - 1:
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

        for call in turn["tool_calls"]:
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
            except json.JSONDecodeError:
                args = {}
                result = f"[工具执行失败] 参数不是合法的 JSON：{raw_args}"
            else:
                if emit:
                    emit({"type": "tool_start", "name": name, "args": args})
                result = tools.run_tool(name, args)

            if len(result) > MAX_RESULT_CHARS:
                result = result[:MAX_RESULT_CHARS] + "\n…（结果过长已截断）"

            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id") or f"call_{round_no}",
                "content": result,
            })
            if emit:
                emit({"type": "tool_result", "name": name, "preview": _brief(result, 160)})
            trace.append({
                "round": round_no, "step": tag, "action": "tool", "tool": name,
                "args": args, "result_preview": _brief(result, 80),
                "seconds": turn["seconds"],
            })
            if verbose:
                print(f"        调用 {name}({json.dumps(args, ensure_ascii=False)})")
                print(f"        → {_brief(result, 70)}")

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
            turn = model_client.chat(messages, on_delta=on_delta)
            budget.spend(turn["tokens"])
            text = turn["text"] or "（信息不足，暂时无法回答）"
        except model_client.ModelError as err:
            text = f"[收口失败] {err}"

    return {"text": text, "rounds": rounds, "stopped_by": stopped_by}


def _make_plan(state, lessons_text, budget, trace, verbose=False):
    """PLAN 动作。失败不抛异常，退化成单步（等价于 ReAct），功能不丢。"""
    prompt = PLAN_PROMPT.format(
        max_steps=config.MAX_STEPS, lessons=lessons_text or "", goal=state.goal
    )
    try:
        turn = model_client.chat([{"role": "user", "content": prompt}])
    except model_client.ModelError as err:
        trace.append({"round": 0, "action": "plan", "status": "plan_error",
                      "result_preview": _brief(err, 60)})
        state.plan = [Step(id=1, goal=state.goal)]
        return "plan_error"
    budget.spend(turn["tokens"])

    data = _parse_json_object(turn["text"])
    goals = _steps_from_json(data, config.MAX_STEPS) if data else []

    if not goals:
        status = "plan_unparsable" if data else "plan_no_json"
        trace.append({"round": 0, "action": "plan", "status": status,
                      "result_preview": _brief(turn["text"], 80)})
        state.plan = [Step(id=1, goal=state.goal)]
        return status

    state.plan = [Step(id=i, goal=g) for i, g in enumerate(goals, 1)]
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
        if s.id >= before_id or s.status != "done" or not s.result:
            continue
        lines.append(f"- {s.goal}：{_brief(s.result, limit)}")
    return "\n".join(lines)


def _execute(state, budget, trace, verbose=False, emit=None, skill=None, history=None):
    """EXECUTE 动作。

    direct/react 模式：整件事当成一步跑（ReAct，最多 6 轮）。
    plan 模式：跑当前第一个 pending 步骤，**用独立的一小段消息账本**，
    只装"总目标 + 当前这步 + 前序步骤的精简结果 + 这步自己的工具结果"。

    history：跨请求的对话历史（组件④给），放在 system 之后、当前问题之前，
    让模型记得之前聊过什么——但只保留最近几轮，旧的不回放。
    """
    if not state.plan:
        # 没有计划 → 说明是 direct / react 模式，整件事一步跑完
        messages = [{"role": "system", "content": _system_prompt(skill)}]
        messages.extend(_history_block(history))
        messages.append({"role": "user", "content": state.goal})
        give_tools = state.mode != "direct"
        out = (_drive(messages, budget, trace, MAX_ROUNDS, verbose, emit=emit, skill=skill)
               if give_tools
               else _direct_answer(messages, budget, trace, verbose, emit=emit))
        state.last_result = out["text"]
        state.last_verdict = "failed" if out["stopped_by"] in ("loop_detected", "error") else "success"
        state.finished_hint = out["stopped_by"]
        return

    step = state.pending_steps()[0]
    parts = [f"总目标：{state.goal}", f"当前这一步：{step.goal}"]
    if config.STEP_CONTEXT == "carry":
        carried = _carried_context(state.plan, step.id)
        if carried:
            parts.append("前面几步已经拿到的信息（仅供参考，不要重复去查）：\n" + carried)
    parts.append("只完成当前这一步，不要顺手做别的事。")

    messages = [
        {"role": "system", "content": _system_prompt(skill)},
    ]
    messages.extend(_history_block(history))
    messages.append({"role": "user", "content": "\n\n".join(parts)})
    before = len(trace)
    out = _drive(messages, budget, trace, config.STEP_ROUNDS, verbose,
                 tag=f"step{step.id}", emit=emit, skill=skill)
    step.tool_calls = sum(1 for t in trace[before:] if t.get("action") == "tool")

    step.result = (out["text"] or "").strip()[:STEP_RESULT_CHARS]
    failed = (out["stopped_by"] in ("loop_detected", "error")) or not step.result
    step.status = "failed" if failed else "done"
    state.last_verdict = "failed" if failed else "success"

    trace.append({"round": step.id, "action": "step", "status": step.status,
                  "args": {"goal": step.goal}, "result_preview": _brief(step.result, 80)})
    if verbose:
        print(f"        第 {step.id} 步 {'✓' if not failed else '✗'} {_brief(step.result, 60)}")


def _direct_answer(messages, budget, trace, verbose=False, emit=None):
    """direct 档：不带工具清单，模型物理上不可能调工具。"""
    on_delta = (lambda chunk: emit({"type": "delta", "text": chunk})) if emit else None
    try:
        turn = model_client.chat(messages, on_delta=on_delta)
    except model_client.ModelError as err:
        return {"text": f"[回答失败] {err}", "rounds": 1, "stopped_by": "error"}
    budget.spend(turn["tokens"])
    trace.append({"round": 1, "action": "answer", "seconds": turn["seconds"], "mode": "direct"})
    if verbose:
        print(f"        直接作答（{turn['seconds']}s，未调用工具）")
    return {"text": turn["text"] or "", "rounds": 1, "stopped_by": "done"}


def _reflect(state, budget, trace, verbose=False, emit=None):
    """REFLECT 动作：回头看一眼够不够。

    返回 {"enough": bool|None, "reason": str, "missing": str}
    enough 为 None 表示"没听清"（解析失败）——这时第 3 层会接手。
    """
    prompt = REFLECT_PROMPT.format(goal=state.goal, done=state.brief_progress(200))
    try:
        turn = model_client.chat([{"role": "user", "content": prompt}])
    except model_client.ModelError as err:
        return {"enough": True, "reason": "反思不可用，按已完成处理", "missing": ""}
    budget.spend(turn["tokens"])

    data = _parse_json_object(turn["text"])
    if not isinstance(data, dict):
        # 解析不出来 → 返回 None，交给第 3 层（不在这里擅自决定，也不死循环）
        result = {"enough": None, "reason": "反思结果无法解析", "missing": ""}
    else:
        enough = data.get("enough")
        result = {
            "enough": None if enough is None else bool(enough),
            "reason": " ".join(str(data.get("reason") or "").split())[:200],
            "missing": " ".join(str(data.get("missing") or "").split())[:200],
        }

    # 把结论挂到步骤上，避免下一步重复反思。
    # 中途反思（因某步失败触发）只标记失败的步骤，成功的留着收尾反思再覆盖；
    # 收尾反思则覆盖所有还没标记过的步骤。
    scope = getattr(state, "reflection_scope", "final")
    for s in state.plan:
        if s.status == "pending" or s.reflection:
            continue
        if scope == "step" and s.status != "failed":
            continue
        s.reflection = result["reason"]

    state.reflected_final = True
    state.last_reflection = result
    if emit:
        emit({"type": "reflect",
              "verdict": {True: "enough", False: "not_enough", None: "unclear"}[result["enough"]],
              "reason": result["reason"] or result["missing"]})
    trace.append({"round": 0, "action": "reflect",
                  "status": {True: "enough", False: "not_enough", None: "unclear"}[result["enough"]],
                  "result_preview": _brief(result["reason"] or result["missing"], 80)})
    if verbose:
        label = {True: "够了", False: "还不够", None: "没说清"}[result["enough"]]
        print(f"        [反思] {label}：{_brief(result['reason'] or result['missing'], 60)}")
    return result


def _replan(state, budget, trace, verbose=False, emit=None):
    """REPLAN 动作：只补没做的部分，不重复已完成步骤。"""
    missing = getattr(state, "last_reflection", {}) or {}
    done_lines = [f"{s.id}. {s.goal}（{s.status}）" for s in state.plan]
    prompt = REPLAN_PROMPT.format(
        max_steps=config.MAX_STEPS, goal=state.goal, done="\n".join(done_lines),
        missing=missing.get("missing") or "（反思没说清楚，请自己判断还差什么）",
    )
    try:
        turn = model_client.chat([{"role": "user", "content": prompt}])
    except model_client.ModelError as err:
        if verbose:
            print(f"        [重规划] 调用失败：{err}")
        return False
    budget.spend(turn["tokens"])

    goals = _steps_from_json(_parse_json_object(turn["text"]), config.MAX_STEPS)
    if not goals:
        return False

    offset = max(s.id for s in state.plan)
    new_steps = [Step(id=offset + i, goal=g) for i, g in enumerate(goals, 1)]
    state.plan.extend(new_steps)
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


def _summarize(state, budget, trace, verbose=False, emit=None):
    """FINISH 动作：把各步结果汇总成给用户的答案（不能省，否则暴露中间产物）。"""
    if not state.plan:
        return getattr(state, "last_result", None) or ""

    info_lines = []
    for s in state.plan:
        if s.status == "done" and s.result:
            info_lines.append(f"· {s.goal}\n  {_brief(s.result, STEP_RESULT_CHARS)}")
        elif s.status == "failed":
            info_lines.append(f"· {s.goal}（这一步没做成）")

    if not info_lines:
        return "这一步都没查到内容，我没能回答这个问题。请换个说法或补充一点信息。"

    prompt = SUMMARIZE_PROMPT.format(goal=state.goal, info="\n".join(info_lines))
    on_delta = (lambda chunk: emit({"type": "delta", "text": chunk})) if emit else None
    try:
        turn = model_client.chat([{"role": "user", "content": prompt}], on_delta=on_delta)
        budget.spend(turn["tokens"])
        return (turn["text"] or "").strip() or "\n".join(info_lines)
    except model_client.ModelError:
        return "\n".join(info_lines)


# ---------- 块5：主循环 ----------


def _should_escalate(state, trace):
    """react 跑完，判断要不要升到 plan（判轻了就加码）。"""
    if getattr(state, "finished_hint", None) in ("max_rounds", "loop_detected"):
        return True
    failures = sum(1 for t in trace
                   if t.get("action") == "tool" and "工具执行失败" in (t.get("result_preview") or ""))
    return failures >= 2


def run(user_text, history=None, resume_answer=None, verbose=True, emit=None, skill=None):
    """跑一轮完整的 Agent 循环。

    history        ：跨请求的对话历史（组件④给）。会回放进模型上下文
                     （最近 HISTORY_REPLAY_ROUNDS 轮，旧的丢），模型记得之前聊过什么
    resume_answer  ：上一轮 ASK_USER 的用户回复。传了就不再重复问，直接把它拼进目标。
    emit           ：可选的事件回调（流式输出用）。每有调度决策/工具调用/答案增量
                     就调一次 emit(event_dict)；不传则行为与原来完全一致。
    skill          ：技能 id（见 tools.SKILLS）。决定模型能看到哪些工具和技能提示词。

    返回结构保持向下兼容，main.py / session_store / tracer 都不用改。
    """
    started = time.time()
    trace_id = "t" + datetime.now().strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:4]

    budget = Budget()
    trace = []

    lessons = reflexion.recall(user_text) if config.REFLEXION_ON else []
    lessons_text = reflexion.format_for_prompt(lessons)
    if verbose and lessons:
        print(f"[经验本] 翻到 {len(lessons)} 条历史教训，已塞进计划提示词")

    goal = user_text
    if resume_answer:
        goal = f"{user_text}（用户补充：{resume_answer}）"

    state = AgentState(goal=goal, mode=_choose_mode(user_text))
    score = _plan_score(user_text)
    if emit:
        emit({"type": "status", "text": f"起步档位：{state.mode}（复杂度 {score}）"})
    if verbose:
        print(f"[调度] 起步档位：{state.mode}（复杂度 {score}，阈值 {PLAN_THRESHOLD}）")

    # ASK_USER 的判定放在最前面：信息不全就别浪费后面的调用
    if not resume_answer:
        state.ask = _needs_clarification(user_text, history)

    answer = ""
    stopped_by = "done"
    guard = 0
    max_actions = 4 + config.MAX_STEPS * 2 + config.MAX_REPLANS * 2   # 防兜底失效时无限循环

    while not state.finished and guard < max_actions:
        guard += 1
        action, reason, layer = decide_action(state, budget, resume_answer)

        # 第 3 层：规则判不出来，才花一次模型调用
        if action is None:
            action, reason = _meta_llm(state, budget, trace, verbose)
            layer = LAYER_MODEL

        if verbose:
            print(f"  [{guard}] {action}（第 {layer} 层）—— {reason}")
        state.actions.append({"action": action, "reason": reason, "layer": layer})
        if emit:
            emit({"type": "action", "action": action, "reason": reason, "layer": layer})

        # ---------- 执行动作 ----------
        if action == A_ASK_USER:
            stopped_by = "ask_user"
            answer = state.ask["question"]
            if emit:
                emit({"type": "ask", "question": answer})
            break

        if action == A_PLAN:
            plan_status = _make_plan(state, lessons_text, budget, trace, verbose)
            if plan_status == "ok" and emit:
                emit({"type": "plan", "steps": [s.goal for s in state.plan]})
            if plan_status != "ok" and verbose:
                print(f"        计划降级：{plan_status}（等价于按 ReAct 跑）")

        elif action == A_EXECUTE:
            _execute(state, budget, trace, verbose, emit=emit, skill=skill, history=history)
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
            _reflect(state, budget, trace, verbose, emit=emit)
            # 结论不在这里消费：下一轮 decide_action 会读 state.last_reflection
            # 来决定 REPLAN / FINISH / 交给第 3 层。这样"谁决定"只在一个地方。

        elif action == A_REPLAN:
            if not _replan(state, budget, trace, verbose, emit=emit):
                stopped_by = "replan_empty"
                state.finished = True

        elif action == A_FINISH:
            state.finished = True
            if budget.remaining_ratio() < BUDGET_FINISH_RATIO:
                stopped_by = "budget_guard"

    if guard >= max_actions and not state.finished:
        stopped_by = "action_guard"
        state.finished = True

    # ---------- 收口输出 ----------
    if stopped_by != "ask_user":
        answer = _summarize(state, budget, trace, verbose, emit=emit)
        if budget.reason() == "time_budget":
            answer = errors.MSG_TIME_BUDGET.format(seconds=config.MAX_SECONDS) + "\n\n" + answer
        elif budget.reason() == "token_budget":
            answer = errors.MSG_TOKEN_BUDGET.format(tokens=budget.tokens) + "\n\n" + answer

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

    return {
        "answer": answer,
        "rounds": len([t for t in trace if t.get("action") == "tool"]) or 1,
        "stopped_by": stopped_by,
        "tool_trace": trace,
        "tokens": budget.tokens,
        "seconds": round(time.time() - started, 2),
        "trace_id": trace_id,
        # ↓ 新增字段（老字段一个没动，main.py / session_store / tracer 不用改）
        "mode": state.mode,
        "plan": [s.to_dict() for s in state.plan],
        "reflections": [getattr(state, "last_reflection", {})] if getattr(state, "last_reflection", None) else [],
        "replans": state.replan_count,
        "complexity": score,
        "actions": state.actions,          # 走过的动作序列，含用了第几层
        "ask": state.ask,                  # 非 None 表示在等用户补充信息
    }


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
