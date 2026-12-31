"""M00 · Contract 层测试。

覆盖面（对应 docs/plans/2026-09-18-harness-modular-blueprint.md M00 的独立验收）：
    契约校验 / 缺字段 / 非法枚举 / 错误序列化 / 版本兼容 / JSON 安全。
纯逻辑，不依赖模型服务，随时能跑。

跑法：python test_contracts.py
"""

import sys
from typing import Callable

import contracts
import errors
from contracts import (
    ApprovalDecision,
    ApprovalRequest,
    Citation,
    ContractModel,
    ContextPack,
    ContextSection,
    ModeDecision,
    MemoryItem,
    MemoryItem,
    PlanStep,
    PromptContextPack,
    ReflectionVerdict,
    RunEvent,
    RunRequest,
    RunResult,
    SearchHit,
    SearchQuery,
    SkillManifest,
    ToolAction,
    ToolCall,
    ToolObservation,
    ToolResult,
    ToolSpec,
    json_safe,
    require_version,
)
from contracts import from_registry_spec

PASS, FAIL = "PASS", "FAIL"
_results = []


def check(name, cond, detail=""):
    _results.append((PASS if cond else FAIL, name))
    if cond:
        print(f"  [通过] {name}")
    else:
        print(f"  [失败] {name} —— {detail if detail else '条件不成立'}")
        if "pytest" in sys.modules:  # pytest 不看 run_all 的返回值,失败必须抛出才算失败
            raise AssertionError("检查失败: " + str(name))



def invalid_constructor(fn: Callable[[], ContractModel]):
    """构造应失败（缺字段 / 非法枚举 / 类型错）。失败返回异常类型名，成功返回 None。"""
    try:
        fn()
    except Exception:  # pydantic ValidationError 等一律视为"应该拦住的非法输入"
        return True
    return False


# -------------------- 契约校验 / 缺字段 --------------------

def test_required_fields():
    check("RunRequest 缺 text 被拦", invalid_constructor(lambda: RunRequest()), "应抛 ValidationError")

    r = RunRequest(text="你好")
    check("RunRequest 合法构建", r.text == "你好")

    decision = ModeDecision(
        mode="plan",
        complexity="high",
        determinism="fixed",
        quality_requirement="normal",
        needs_tools=True,
        reasons=["多目标"],
    )
    check("ModeDecision 可构建", decision.mode == "plan")

    memory = MemoryItem(
        owner_id="alice", kind="semantic", key="language", content="中文",
    )
    check("MemoryItem 保存来源和范围", memory.source_type == "user_confirmed" and memory.scope == "user")

    memory = MemoryItem(
        owner_id="alice", kind="semantic", key="language", content="中文",
    )
    check("MemoryItem 保存来源和范围", memory.source_type == "user_confirmed" and memory.scope == "user")


def test_extra_forbidden():
    # extra=forbid：多传未声明字段必须报错，避免写错的字段一路藏到运行深处
    check("RunRequest 多余字段被拦",
          invalid_constructor(lambda: RunRequest(text="x", bogus=1)),
          "超出的未知字段应抛错")

    tt = ToolCall(name="read_file", args={"path": "a.md"})
    check("ToolCall 合法构建", tt.name == "read_file")


def test_tool_contract():
    spec = from_registry_spec({
        "name": "read_file",
        "description": "读文件",
        "parameters": {"path": {"type": "string"}},
        "required": ["path"],
    })
    check("from_registry_spec 转 ToolSpec", isinstance(spec, ToolSpec) and spec.required == ["path"])

    check("ToolSpec 缺 name 被拦",
          invalid_constructor(lambda: ToolSpec()), "name 是必需字段应抛错")
    check("ToolResult 重试标记", ToolResult(ok=False, error="锁住", retryable=True).retryable is True)

    action = ToolAction(id="call-1", name="read_file", args={"path": "a.md"}, step_id=2)
    check("ToolAction 保存调用身份和步骤",
          action.id == "call-1" and action.name == "read_file" and action.step_id == 2)
    check("ToolAction 非法 risk 被拦",
          invalid_constructor(lambda: ToolAction(id="call-2", name="read_file", risk="critical")),
          "risk 只能是 low/medium/high")

    observation = ToolObservation(
        action_id="call-1", tool="read_file", ok=True, content="正文",
        facts=["读取成功"], evidence=["a.md"], files_changed=[],
    )
    check("ToolObservation 保存结构化结果",
          observation.ok and observation.facts == ["读取成功"] and observation.evidence == ["a.md"])
    check("ToolObservation 可 JSON 序列化",
          isinstance(observation.to_json(), str) and '"action_id": "call-1"' in observation.to_json())


def test_plan_contract():
    step = PlanStep(id=1, goal="读取 A", acceptance_criteria=["拿到正文"])
    check("PlanStep 保存目标与验收标准",
          step.status == "pending" and step.acceptance_criteria == ["拿到正文"])

    verdict = ReflectionVerdict(
        enough=False, reason="证据不足", missing=["A 的正文"],
        next_action="replan", confidence="high", trigger="missing_evidence",
    )
    check("ReflectionVerdict 保存下一动作和触发原因",
          verdict.next_action == "replan" and verdict.trigger == "missing_evidence")
    check("ReflectionVerdict 非法 next_action 被拦",
          invalid_constructor(lambda: ReflectionVerdict(enough=False, next_action="continue")),
          "next_action 必须是受支持动作")


def test_prompt_context_contract():
    section = ContextSection(
        name="history",
        messages=[{"role": "user", "content": "你好"}],
        estimated_tokens=4,
        original_tokens=6,
        truncated=True,
    )
    pack = PromptContextPack(
        stage="react", sections=[section], output_reserve=128, total_estimated_tokens=132,
        compression_actions=["history:truncate_latest"],
    )
    check("PromptContextPack 保存分段预算与压缩动作",
          pack.stage == "react" and pack.sections[0].name == "history"
          and pack.output_reserve == 128)
    check("PromptContextPack 可 JSON 序列化",
          '"compression_actions"' in pack.to_json())
    check("ContextSection 负 token 被拦",
          invalid_constructor(lambda: ContextSection(name="history", estimated_tokens=-1)),
          "estimated_tokens 不能为负数")


# -------------------- 非法枚举 / 类型约束 --------------------

def test_illegal_enums_and_types():
    check("ApprovalRequest risk 非法枚举被拦",
          invalid_constructor(lambda: ApprovalRequest(id="r1", action="write", risk="very-high")),
          "'very-high' 不在 low/medium/high 应抛错")
    check("ApprovalDecision decision 非法枚举被拦",
          invalid_constructor(lambda: ApprovalDecision(request_id="r1", decision="maybe")),
          "'maybe' 不在 allow/deny 应抛错")
    check("SkillManifest bool 字段传非法值被拦",
          invalid_constructor(lambda: SkillManifest(name="s", disable_model_invocation="maybe")),
          "'maybe' 不是合法 bool 字面量应抛错")
    check("SearchQuery top_k 越界被拦",
          invalid_constructor(lambda: SearchQuery(text="q", top_k=0)),
          "top_k=0 < 1 应抛错")
    check("Citation number 越界被拦",
          invalid_constructor(lambda: Citation(number=0, document="a.md")),
          "number=0 < 1 应抛错")


# -------------------- 错误序列化 --------------------

def test_error_serialization():
    e = errors.HarnessError("tool.boundary", "路径越界", retryable=False, evidence=["a.md:3"])
    d = e.to_dict()
    check("HarnessError 四要素齐全",
          all(k in d for k in ("code", "message", "retryable", "evidence")))
    check("HarnessError code 正确", d["code"] == "tool.boundary")
    import json
    check("HarnessError to_json 可解析",
          json.loads(e.to_json())["retryable"] is False)

    ok = errors.HarnessError("net.down")
    check("HarnessError 默认 retryable=False", ok.retryable is False)
    check("HarnessError 默认 message=code",
          ok.message == "net.down" and ok.evidence == [])


# -------------------- 版本兼容 --------------------

def test_version():
    check("版本已导出", isinstance(contracts.CONTRACT_VERSION, str) and contracts.CONTRACT_VERSION)
    require_version(contracts.CONTRACT_VERSION)  # 自身版本应通过
    check("非法版本被拦", raises(lambda: require_version("99.0"), ValueError) is ValueError,
          "应抛 ValueError")


# -------------------- JSON 安全 --------------------

def test_json_safe():
    check("标量直通", json_safe(3) == 3)
    check("dict/list 递归", json_safe({"a": [1, "x"]}) == {"a": [1, "x"]})

    ctx = ContextPack(chunks=[SearchHit(document="a.md", start_line=1, end_line=3)],
                      citations=[Citation(number=1, document="a.md", start_line=1, end_line=3)])
    d = json_safe(ctx)
    check("ContextPack 契约 JSON 化", d["citations"][0]["number"] == 1)

    result = RunResult(answer="ok", stopped_by="done")
    import json
    check("RunResult to_json 可序列化", isinstance(json.loads(result.to_json()), dict))

    decision_json = ModeDecision(mode="react").to_json()
    check("ModeDecision to_json 可序列化",
          json.loads(decision_json)["mode"] == "react")

    event = RunEvent(
        type="run_started", sequence=1, trace_id="trace-1", run_id="run-1",
        payload={"question": "你好"},
    )
    check("RunEvent to_json 可序列化",
          json.loads(event.to_json())["sequence"] == 1)
    check("RunEvent 非法 sequence 被拦",
          invalid_constructor(lambda: RunEvent(
              type="run_started", sequence=0, trace_id="trace-1", run_id="run-1"
          )), "sequence 必须从 1 开始")

    check("未知类型被 json_safe 拦截",
          raises(lambda: json_safe(object()), TypeError) is TypeError, "应抛 TypeError")


def raises(fn: Callable, exc):
    try:
        fn()
    except exc:
        return exc
    return None


def run_all():
    print("== 契约校验 / 缺字段 ==")
    test_required_fields()
    test_extra_forbidden()
    print("== Tool 契约 ==")
    test_tool_contract()
    print("== Plan / Reflection 契约 ==")
    test_plan_contract()
    print("== Prompt Context 契约 ==")
    test_prompt_context_contract()
    print("== 非法枚举 / 类型约束 ==")
    test_illegal_enums_and_types()
    print("== 错误序列化 ==")
    test_error_serialization()
    print("== 版本兼容 ==")
    test_version()
    print("== JSON 安全 ==")
    test_json_safe()
    print("\n== 汇总 ==")
    passed = sum(1 for s, _ in _results if s == PASS)
    failed = len(_results) - passed
    print(f"{passed} 通过，{failed} 失败，共 {len(_results)} 项")
    return failed


if __name__ == "__main__":
    sys.exit(1 if run_all() else 0)
