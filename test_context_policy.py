"""ContextPolicy 与 ContextValidator 的行为测试。"""

import sys

from contracts import ContextSection, PromptContextPack
from context_policy import ContextPolicy, ContextValidator
from prompt_context import PromptContextBuilder


PASS, FAIL = "PASS", "FAIL"
_results = []


def check(name, actual, expected=True):
    ok = actual == expected
    _results.append((PASS if ok else FAIL, name))
    print(f"  [{'通过' if ok else '失败'}] {name}")
    if not ok:
        print(f"         实际={actual!r} 期望={expected!r}")
        if "pytest" in sys.modules:  # pytest 不看 run_all 的返回值,失败必须抛出才算失败
            raise AssertionError("检查失败: " + str(name))



def test_profiles_and_pressure():
    print("== ContextPolicy 档位和压力 ==")
    for profile, total in (("3k", 3000), ("4k", 4000), ("6k", 6000)):
        policy = ContextPolicy.from_profile(profile)
        check(f"{profile} 原始窗口正确", policy.total_budget, total)
        check(f"{profile} 有效硬上限小于等于原始窗口",
              policy.effective_limit <= policy.total_budget)
        check(f"{profile} 输出预留不超过硬上限",
              policy.output_reserve < policy.effective_limit)

    policy = ContextPolicy(total_budget=1000, output_reserve=100, safety_margin=100)
    check("低于软阈值时为 normal", policy.pressure(500), "normal")
    check("超过软阈值时为 compress", policy.pressure(730), "compress")
    check("超过紧急阈值时为 urgent", policy.pressure(860), "urgent")
    check("超过有效硬上限时为 exhausted", policy.pressure(901), "exhausted")


def test_validator_required_sections_and_budget():
    print("== ContextValidator 必需段和预算 ==")
    policy = ContextPolicy(total_budget=300, output_reserve=50, safety_margin=20)
    validator = ContextValidator(policy)
    valid_pack = PromptContextPack(
        stage="react",
        sections=[
            ContextSection(name="system", messages=[{"role": "system", "content": "规则"}], estimated_tokens=20, original_tokens=20),
            ContextSection(name="goal", messages=[{"role": "user", "content": "目标"}], estimated_tokens=20, original_tokens=20),
        ],
        output_reserve=50,
        total_estimated_tokens=90,
    )
    result = validator.validate(valid_pack)
    check("合法 pack 通过", result.valid)

    missing_goal = valid_pack.model_copy(update={
        "sections": [valid_pack.sections[0]],
        "total_estimated_tokens": 70,
    })
    result = validator.validate(missing_goal)
    check("缺少 goal 不通过", result.valid, False)
    check("缺失原因可读", any("goal" in error for error in result.errors))

    over_budget = valid_pack.model_copy(update={"total_estimated_tokens": 281})
    result = validator.validate(over_budget)
    check("超过有效硬上限不通过", result.valid, False)
    check("超限原因可读", any("硬上限" in error for error in result.errors))


def test_validator_message_protocol_and_evidence():
    print("== ContextValidator 消息协议和证据 ==")
    policy = ContextPolicy(total_budget=500, output_reserve=50)
    validator = ContextValidator(policy)
    pack = PromptContextPack(
        stage="react",
        sections=[
            ContextSection(name="system", messages=[{"role": "system", "content": "规则"}], estimated_tokens=10, original_tokens=10),
            ContextSection(name="goal", messages=[{"role": "user", "content": "目标"}], estimated_tokens=10, original_tokens=10),
        ],
        output_reserve=50,
        total_estimated_tokens=70,
    )
    messages = [
        {"role": "system", "content": "规则"},
        {"role": "user", "content": "目标"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "a1"}]},
        {"role": "tool", "tool_call_id": "a1", "content": "important.py:7"},
    ]
    result = validator.validate(pack, messages=messages, required_evidence=["important.py:7"])
    check("合法工具链和必要证据通过", result.valid)

    orphan = messages[:-1] + [{"role": "tool", "tool_call_id": "missing", "content": "x"}]
    result = validator.validate(pack, messages=orphan)
    check("孤立 tool 消息不通过", result.valid, False)
    check("孤立 tool 原因可读", any("tool_call_id" in error for error in result.errors))

    result = validator.validate(pack, messages=messages, required_evidence=["missing.py:9"])
    check("缺少必要证据不通过", result.valid, False)
    check("证据缺失原因可读", any("证据" in error for error in result.errors))


def test_builder_uses_effective_policy_budget():
    print("== PromptContextBuilder 接入有效策略额度 ==")
    policy = ContextPolicy.from_profile("3k")
    builder = PromptContextBuilder(policy=policy)
    pack = builder.build(
        system="系统规则" * 20,
        goal="当前目标" * 20,
        history=[{"role": "user", "content": "旧历史" * 800}],
    )
    check("Builder 使用策略后的 pack 不超过有效硬上限",
          pack.total_estimated_tokens <= policy.effective_limit)
    result = builder.validate(pack, messages=builder.to_messages(pack))
    check("Builder 输出可通过最终校验", result.valid)


def run_all():
    test_profiles_and_pressure()
    test_validator_required_sections_and_budget()
    test_validator_message_protocol_and_evidence()
    test_builder_uses_effective_policy_budget()
    passed = sum(status == PASS for status, _ in _results)
    failed = len(_results) - passed
    print(f"{passed} 通过，{failed} 失败，共 {len(_results)} 项")
    return failed


if __name__ == "__main__":
    sys.exit(1 if run_all() else 0)
