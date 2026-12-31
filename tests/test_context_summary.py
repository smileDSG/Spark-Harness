"""稳定会话摘要与 summary ContextSection 的行为测试。"""

import sys

from budget import BudgetLedger
from context_summary import RollingSummaryBuilder
from prompt_context import PromptContextBuilder, TokenizerAdapter, set_tokenizer, tokenizer_error_stats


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



def test_trigger_and_versioned_summary():
    print("== 滚动摘要触发、版本和回退 ==")
    history = [
        {"role": "user", "content": "用户已经确认使用 Python"},
        {"role": "assistant", "content": "记录技术选择"},
        {"role": "user", "content": "项目目录是 notes"},
        {"role": "assistant", "content": "已确认工作区范围"},
        {"role": "user", "content": "最近的问题是上下文超限"},
        {"role": "assistant", "content": "将按 token 预算处理"},
        {"role": "user", "content": "继续做策略校验"},
        {"role": "assistant", "content": "先补 ContextPolicy"},
    ]
    builder = RollingSummaryBuilder(recent_messages=2, max_summary_tokens=80)
    check("超过窗口时触发摘要", builder.should_summarize(history))
    summary = builder.build(history)
    check("摘要保留旧消息事实", "Python" in summary.text and "上下文" in summary.text)
    check("摘要记录覆盖消息数", summary.covered_messages, 6)
    check("摘要有来源和版本", (summary.source, summary.version), ("deterministic", 1))

    next_summary = builder.build(history, previous=summary)
    check("后续摘要版本递增", next_summary.version, 2)
    fallback = builder.fallback(history, previous=summary, reason="model_timeout")
    check("摘要失败保留旧摘要", fallback.text == summary.text)
    check("回退状态可观察", fallback.fallback)


def test_summary_section_is_budgeted_and_injected():
    print("== summary ContextSection 独立预算 ==")
    ledger = BudgetLedger(token_budget=1000)
    summary = {
        "text": "用户已确认中文回答；项目目录为 notes",
        "version": 3,
        "source": "deterministic",
        "covered_messages": 6,
    }
    builder = PromptContextBuilder(total_budget=180, output_reserve=20)
    pack = builder.build(
        system="系统规则", goal="继续处理", summary=summary,
        history=[{"role": "user", "content": "旧历史" * 100}], ledger=ledger,
    )
    section = next(item for item in pack.sections if item.name == "summary")
    text = "\n".join(message["content"] for message in section.messages)
    check("summary 作为独立 section", section.estimated_tokens > 0)
    check("summary 元数据进入上下文", "version=3" in text and "covered_messages=6" in text)
    check("summary 事实被注入", "项目目录为 notes" in text)
    check("summary 独立记账", ledger.snapshot()["context_estimates"][-1]["by_category"]["summary"], section.estimated_tokens)
    check("summary 不让总预算超限", pack.total_estimated_tokens <= 180)


def test_incremental_summary_uses_message_cursor():
    print("== 增量摘要游标与 tokenizer 适配器 ==")
    history = [
        {"message_id": 1, "role": "user", "content": "确认使用 Python"},
        {"message_id": 2, "role": "assistant", "content": "已记录 Python"},
        {"message_id": 3, "role": "user", "content": "目录是 notes"},
        {"message_id": 4, "role": "assistant", "content": "已确认目录"},
        {"message_id": 5, "role": "user", "content": "继续做摘要"},
        {"message_id": 6, "role": "assistant", "content": "先保留最近消息"},
    ]
    builder = RollingSummaryBuilder(recent_messages=2, max_summary_tokens=120)
    first = builder.build(history)
    check("首轮摘要记录消息游标", first.covered_message_id, 4)
    expanded = history + [
        {"message_id": 7, "role": "user", "content": "增加 CAS"},
        {"message_id": 8, "role": "assistant", "content": "按版本保护写入"},
    ]
    second = builder.build(expanded, previous=first)
    check("增量摘要只推进新淘汰消息", second.covered_message_id, 6)
    check("增量摘要累计覆盖数", second.covered_messages, 6)
    check("增量摘要保留旧事实", "Python" in second.text)
    same = builder.build(expanded, previous=second)
    check("没有新消息时版本不变", same.version, second.version)
    previous = set_tokenizer(TokenizerAdapter("heuristic"))
    try:
        check("tokenizer 误差统计", tokenizer_error_stats([(10, 12), (20, 20), (30, 34)]),
              {"samples": 3, "p50": 2, "p95": 4, "mean": 2.0})
    finally:
        set_tokenizer(previous)


def run_all():
    test_trigger_and_versioned_summary()
    test_summary_section_is_budgeted_and_injected()
    test_incremental_summary_uses_message_cursor()
    passed = sum(status == PASS for status, _ in _results)
    failed = len(_results) - passed
    print(f"{passed} 通过，{failed} 失败，共 {len(_results)} 项")
    return failed


if __name__ == "__main__":
    sys.exit(1 if run_all() else 0)
