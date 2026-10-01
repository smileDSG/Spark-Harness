from context_summary import RollingSummaryBuilder
from summary_generator import CallableSummaryGenerator, DeterministicSummaryGenerator


def _history():
    return [
        {"message_id": 1, "role": "user", "content": "确认使用 Python"},
        {"message_id": 2, "role": "assistant", "content": "已记录"},
        {"message_id": 3, "role": "user", "content": "目录是 notes"},
        {"message_id": 4, "role": "assistant", "content": "已确认"},
    ]


def test_deterministic_generator_keeps_existing_behavior():
    generator = DeterministicSummaryGenerator(
        RollingSummaryBuilder(recent_messages=1, max_summary_tokens=80)
    )
    result = generator.generate(_history())
    assert result is not None
    assert "Python" in result.text


def test_callable_generator_uses_model_candidate():
    candidate = {"text": "模型摘要", "version": 2, "covered_message_id": 3}
    generator = CallableSummaryGenerator(lambda history, previous=None: candidate)
    assert generator.generate(_history()) is candidate


def test_callable_generator_falls_back_when_model_fails():
    def failed_model(history, previous=None):
        raise TimeoutError("model timeout")

    generator = CallableSummaryGenerator(
        failed_model,
        fallback=DeterministicSummaryGenerator(
            RollingSummaryBuilder(recent_messages=1, max_summary_tokens=80)
        ),
    )
    result = generator.generate(_history())
    assert result is not None
    assert "Python" in result.text


def test_agent_state_can_inject_summary_generator():
    from agent_loop import AgentState, _build_prompt_messages
    from budget import BudgetLedger

    candidate = {"text": "注入的摘要", "version": 1, "covered_message_id": 3}
    state = AgentState(
        "继续处理",
        summary_generator=CallableSummaryGenerator(
            lambda history, previous=None: candidate
        ),
    )
    _build_prompt_messages(
        state,
        BudgetLedger(token_budget=4000),
        history=_history(),
    )
    assert state.history_summary["text"] == "注入的摘要"
    assert state.summary_quality["accepted"] is True

