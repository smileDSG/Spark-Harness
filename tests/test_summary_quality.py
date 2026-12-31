"""稳定摘要质量门的确定性回归。"""

from summary_quality import choose_summary, evaluate_summary


def test_accepts_monotonic_summary_with_required_facts():
    previous = {
        "text": "用户已确认使用 Python",
        "version": 1,
        "covered_message_id": 4,
    }
    candidate = {
        "text": "用户已确认使用 Python；项目目录为 notes",
        "version": 2,
        "covered_message_id": 6,
    }
    report = evaluate_summary(
        candidate,
        previous=previous,
        max_tokens=80,
        required_facts=("Python", "notes"),
    )
    assert report.accepted
    assert report.retained_facts == ("Python", "notes")
    assert choose_summary(candidate, previous, report) is candidate


def test_rejects_regression_and_rolls_back_previous():
    previous = {
        "text": "用户已确认中文回答",
        "version": 3,
        "covered_message_id": 9,
    }
    candidate = {
        "text": "用户已确认英文回答",
        "version": 2,
        "covered_message_id": 8,
    }
    report = evaluate_summary(
        candidate,
        previous=previous,
        required_facts=("中文回答",),
        forbidden_facts=("英文回答",),
    )
    assert not report.accepted
    assert {
        "version_regressed",
        "cursor_regressed",
        "required_fact_missing",
        "forbidden_fact_present",
    } <= set(report.reason_codes)
    assert choose_summary(candidate, previous, report) is previous


def test_rejects_empty_and_over_budget_summary():
    previous = {"text": "保留旧版本", "version": 1, "covered_message_id": 2}
    empty = evaluate_summary({"text": "", "version": 2}, previous=previous)
    assert not empty.accepted
    assert "empty_summary" in empty.reason_codes

    oversized = evaluate_summary(
        {"text": "x" * 200, "version": 2, "covered_message_id": 3},
        previous=previous,
        max_tokens=10,
    )
    assert not oversized.accepted
    assert "over_budget" in oversized.reason_codes


def test_agent_loop_exposes_summary_quality_in_result_state():
    from agent_loop import AgentState, _build_prompt_messages
    from budget import BudgetLedger

    state = AgentState("继续处理")
    history = [
        {
            "message_id": index,
            "role": "user" if index % 2 else "assistant",
            "content": f"已确认事实 {index}",
        }
        for index in range(1, 12)
    ]
    _build_prompt_messages(state, BudgetLedger(token_budget=4000), history=history)
    assert state.history_summary
    assert state.summary_quality["accepted"] is True
    assert state.summary_quality["decision"] == "accept_candidate"

