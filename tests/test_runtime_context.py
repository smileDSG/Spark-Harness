"""M01 runtime context and budget ledger independent acceptance tests."""
import json
import sys
from unittest.mock import patch

import agent_loop
from budget import BUDGET_CATEGORIES, BudgetLedger, BudgetLimitError
from contracts import RunRequest
from runtime_context import build_run_context, normalize_workspace

PASS, FAIL = "PASS", "FAIL"
_results = []

def check(name, cond, detail=""):
    _results.append((PASS if cond else FAIL, name))
    print(f"  [{'通过' if cond else '失败'}] {name}" + (f" —— {detail}" if not cond else ""))
    if not cond and "pytest" in sys.modules:  # pytest 不看汇总返回值,失败必须抛出
        raise AssertionError("检查失败: " + str(name))


def raises(fn, exc):
    try:
        fn()
    except exc:
        return True
    return False

class FakeClock:
    def __init__(self, value=100.0):
        self.value = value
    def __call__(self):
        return self.value

def test_budget():
    clock = FakeClock()
    ledger = BudgetLedger(token_budget=100, seconds_budget=10, clock=clock)
    ledger.spend(20, "system")
    ledger.spend(10, "output")
    check("正常预算累计 token", ledger.tokens == 30)
    check("分项消耗可追踪", ledger.snapshot()["spent_by_bucket"]["system"] == 20)
    check("正常预算无原因", ledger.reason() is None)
    check("剩余比例正确", 0.69 < ledger.remaining_ratio() < 0.71)
    limited = BudgetLedger(token_budget=10, seconds_budget=10)
    reservation = limited.reserve(8, "output")
    check("预算预留超限被拦", raises(lambda: limited.reserve(3), BudgetLimitError))
    check("预留失败不污染账本", limited.reserved_tokens == 8)
    limited.release(reservation)
    limited = BudgetLedger(token_budget=10, seconds_budget=10)
    limited.spend(11, stage="react")
    check("已完成调用的超额用量仍会入账", limited.tokens == 11)
    check("超额用量触发停止原因", limited.reason() == "token_budget")
    check("模型调用阶段可追踪", limited.snapshot()["spent_by_stage"]["react"] == 11)
    clock = FakeClock()
    timed = BudgetLedger(token_budget=100, seconds_budget=5, clock=clock)
    clock.value = 105.1
    check("时间超限原因正确", timed.reason() == "time_budget")
    timed.spend(1, stage="direct")
    check("超时后的已完成调用仍会记账", timed.tokens == 1)
    ledger = BudgetLedger(token_budget=100, seconds_budget=10)
    reservation = ledger.reserve(30, "retrieval")
    check("预留进入账本", ledger.reserved_tokens == 30)
    ledger.commit(reservation, actual_tokens=12)
    check("提交只计实际消耗", ledger.tokens == 12 and ledger.reserved_tokens == 0)
    reservation = ledger.reserve(20, "tool_result")
    ledger.release(reservation)
    check("释放归还预留", ledger.reserved_tokens == 0)
    limited = BudgetLedger(token_budget=10, seconds_budget=10)
    limited.reserve(10, "history")
    check("预留超限被拦", raises(lambda: limited.reserve(1, "history"), BudgetLimitError))
    check("预留计入预算原因", limited.reason() == "token_budget")
    ledger = BudgetLedger(token_budget=100, seconds_budget=10)
    ledger.spend(5, "skill")
    payload = json.loads(ledger.to_json())
    check("预算快照可 JSON 化", payload["tokens"] == 5)
    check("快照包含全部分项", len(payload["spent_by_bucket"]) == len(BUDGET_CATEGORIES))

def test_context():
    request = RunRequest(text="整理这份笔记", session_id="req-session")
    ctx = build_run_context(request, session_id="session-42", owner="john", workspace=".",
                            mode="plan", token_budget=500, seconds_budget=20)
    check("session 保留且允许覆盖", ctx.session_id == "session-42")
    check("owner 保留", ctx.owner == "john")
    check("workspace 规范化", ctx.workspace == normalize_workspace("."))
    check("运行模式保留", ctx.mode == "plan")
    check("上下文快照可 JSON 化", isinstance(json.dumps(ctx.snapshot(), ensure_ascii=False), str))
    ledger = BudgetLedger(token_budget=100, seconds_budget=20)
    ledger.spend(7, "history")
    ctx.attach_budget(ledger)
    check("RuntimeContext 绑定同一个 BudgetLedger", ctx.budget is ledger)
    ctx.record_budget("output", tokens=3, metadata={"source": "test"})
    check("绑定后预算由唯一账本累计", ledger.tokens == 10)
    check("上下文快照同步账本事件", len(ctx.snapshot()["budget_events"]) >= 2)
    check("非法运行模式被拦", raises(lambda: build_run_context("x", mode="unsafe"), ValueError))
    check("字符串请求可构建", build_run_context("你好").request.text == "你好")

def test_child_budget_aggregation():
    parent_ledger = BudgetLedger(token_budget=100, seconds_budget=20)
    parent = build_run_context("父任务", token_budget=100, seconds_budget=20, budget=parent_ledger)
    child = parent.child("retrieval", token_budget=40)
    check("子上下文保留父子关系", child.parent_id == parent.context_id)
    check("子上下文使用局部账本", child.budget is not parent.budget and child.budget.scope == "retrieval")
    child.record_budget("retrieval", tokens=12, metadata={"source": "child"})
    check("子账本先记录局部消耗", child.budget.tokens == 12 and parent_ledger.tokens == 0)
    parent.merge_child_budget(child)
    check("父账本汇总子上下文消耗", parent_ledger.tokens == 12)
    check("父账本记录子 scope", any(event.get("event") == "child_budget_merged" for event in parent_ledger.events))
    check("重复合并被拒绝", raises(lambda: parent.merge_child_budget(child), Exception))

def test_loop_budget_integration():
    original_factory = agent_loop.Budget
    budgets = []
    def build_budget():
        budget = original_factory(token_budget=100, seconds_budget=10)
        budgets.append(budget)
        return budget

    turn = {"text": "回答", "tokens": 7, "seconds": 0.1}
    with patch.object(agent_loop, "Budget", side_effect=build_budget), patch.object(agent_loop.model_client, "chat", return_value=turn) as chat, patch.object(agent_loop.reflexion, "recall", return_value=[]):
        result = agent_loop.run("你好", verbose=False)
    budget = budgets[0]
    check("公开 run() 使用新 BudgetLedger", isinstance(budget, BudgetLedger))
    check("direct 用量按阶段写入账本",
          budget.snapshot()["spent_by_stage"]["direct"] == 7)
    check("run() 返回 token 统计不变", result["tokens"] == 7)
    check("run() 的原有结果字段仍在",
          all(key in result for key in ("answer", "rounds", "stopped_by", "tool_trace", "trace_id")))
    check("简单请求仍只调用一次模型", chat.call_count == 1)

def test_loop_budget_enforcement():
    turn = {"text": "简短回答", "tokens": 8, "seconds": 0.1}
    ledger = BudgetLedger(token_budget=5, seconds_budget=30)
    with patch.object(agent_loop, "Budget", return_value=ledger), patch.object(agent_loop.model_client, "chat", return_value=turn) as chat, patch.object(agent_loop.reflexion, "recall", return_value=[]):
        result = agent_loop.run("你好", verbose=False)
    check("token 超限后 Loop 正常收口", result["stopped_by"] == "budget_guard")
    check("token 超限用量完整计入结果", result["tokens"] == 8 and ledger.reason() == "token_budget")
    check("token 超限后没有继续调用模型", chat.call_count == 1)

    clock = FakeClock()
    ledger = BudgetLedger(token_budget=100, seconds_budget=5, clock=clock)
    def finish_after_deadline(*args, **kwargs):
        clock.value += 6
        return {"text": "回答", "tool_calls": [], "tokens": 3, "seconds": 6}
    with patch.object(agent_loop, "Budget", return_value=ledger), patch.object(agent_loop.model_client, "chat", side_effect=finish_after_deadline) as chat, patch.object(agent_loop.reflexion, "recall", return_value=[]):
        result = agent_loop.run("你好", verbose=False)
    check("模型调用期间超时后 Loop 收口", result["stopped_by"] == "budget_guard")
    check("超时调用的实际 token 仍记账", result["tokens"] == 3 and ledger.reason() == "time_budget")
    check("超时后没有再次调用模型", chat.call_count == 1)

def test_loop_stage_accounting():
    replies = iter([
        '{"steps": ["读取A笔记", "读取B笔记"]}',
        "A 笔记记录项目排期，包含三个阶段的节点、负责人以及每阶段需要完成的交付事项。",
        "B 笔记说明技术选型，比较了三种框架的优缺点、实施成本、风险和最终选择理由。",
        '{"enough": true, "reason": "两份笔记信息完整"}',
        "A 关注项目排期，B 关注技术方案，两份内容关注点不同。",
    ])
    calls = []
    def fake_chat(*args, **kwargs):
        calls.append(args)
        return {"text": next(replies), "tool_calls": [], "tokens": 10, "seconds": 0.1}
    ledger = BudgetLedger(token_budget=1000, seconds_budget=30)
    with patch.object(agent_loop, "Budget", return_value=ledger), patch.object(agent_loop.model_client, "chat", side_effect=fake_chat), patch.object(agent_loop.reflexion, "recall", return_value=[]), patch.object(agent_loop.reflexion, "save"):
        result = agent_loop.run("对比一下 A 和 B 两份笔记", verbose=False)
    stages = ledger.snapshot()["spent_by_stage"]
    check("多阶段任务按计划执行并结束", result["mode"] == "plan" and result["stopped_by"] == "done")
    check("各阶段模型调用次数符合流程", len(calls) == 5)
    check("plan / react / reflect / summary token 分账正确",
          (stages["plan"], stages["react"], stages["reflect"], stages["summary"]) == (10, 20, 10, 10))
    check("分阶段总量与 run() token 总量一致", sum(stages.values()) == result["tokens"] == 50)
    context_stages = {pack["stage"] for pack in result["context_packs"]}
    check("每类模型调用都有 PromptContextPack",
          {"plan", "react", "reflect", "summary"}.issubset(context_stages))
    check("Loop 生成的上下文包不超过总预算",
          all(pack["total_estimated_tokens"] <= agent_loop.config.PROMPT_CONTEXT_TOKENS
              for pack in result["context_packs"]))


def test_loop_prompt_context_integration():
    captured = []
    budgets = []
    original_factory = agent_loop.Budget

    def build_budget():
        ledger = original_factory(token_budget=2000, seconds_budget=30)
        budgets.append(ledger)
        return ledger

    def fake_chat(messages, **kwargs):
        captured.append(messages)
        return {"text": "已继续", "tool_calls": [], "tokens": 5, "seconds": 0.1}

    history = [{"role": "user", "content": "A" * 5000}]
    with patch.object(agent_loop, "Budget", side_effect=build_budget), \
            patch.object(agent_loop.config, "PROMPT_CONTEXT_TOKENS", 800), \
            patch.object(agent_loop.config, "OUTPUT_TOKEN_RESERVE", 128), \
            patch.object(agent_loop.model_client, "chat", side_effect=fake_chat), \
            patch.object(agent_loop.reflexion, "recall", return_value=[]):
        result = agent_loop.run("继续分析", history=history, verbose=False)

    sent_text = "\n".join(str(message.get("content") or "") for message in captured[0])
    check("Loop 使用 Builder 后仍保留最新超长历史片段", "AAAA" in sent_text)
    check("Loop 使用 Builder 后仍保留当前目标", "继续分析" in sent_text)
    check("公开结果包含可序列化 context_packs",
          bool(result["context_packs"]) and isinstance(json.dumps(result["context_packs"]), str))
    check("公开 context pack 报告历史截断",
          "history:truncate_latest" in result["context_packs"][0]["compression_actions"])
    check("Loop 账本记录上下文分段估算",
          bool(budgets[0].snapshot()["context_estimates"]))


def test_loop_tool_result_context_pack():
    replies = iter([
        {
            "text": "",
            "tool_calls": [{
                "id": "call-1",
                "function": {"name": "read_file", "arguments": '{"path": "计划.md"}'},
            }],
            "tokens": 5, "seconds": 0.1,
        },
        {"text": "计划内容已读取", "tool_calls": [], "tokens": 5, "seconds": 0.1},
    ])
    with patch.object(agent_loop.model_client, "chat", side_effect=lambda *a, **k: next(replies)), \
            patch.object(agent_loop.tools, "run_tool", return_value="计划.md: 第一阶段完成"), \
            patch.object(agent_loop.reflexion, "recall", return_value=[]):
        result = agent_loop.run("读一下计划.md", verbose=False)

    tool_sections = [
        section
        for pack in result["context_packs"]
        for section in pack["sections"]
        if section["name"] == "tool_result" and section["messages"]
    ]
    check("工具执行后生成 tool_result ContextSection", bool(tool_sections))
    check("工具观察正文进入结构化上下文包",
          bool(tool_sections) and "第一阶段完成" in tool_sections[-1]["messages"][0]["content"])

def run_all():
    print("== BudgetLedger ==")
    test_budget()
    print("== RuntimeContext ==")
    test_context()
    test_child_budget_aggregation()
    print("== Agent Loop 接入 ==")
    test_loop_budget_integration()
    print("== Agent Loop 预算边界 ==")
    test_loop_budget_enforcement()
    print("== 多阶段预算归因 ==")
    test_loop_stage_accounting()
    print("== Prompt Context 接入 ==")
    test_loop_prompt_context_integration()
    test_loop_tool_result_context_pack()
    passed = sum(status == PASS for status, _ in _results)
    failed = len(_results) - passed
    print(f"{passed} 通过，{failed} 失败，共 {len(_results)} 项")
    return failed

if __name__ == "__main__":
    sys.exit(1 if run_all() else 0)
