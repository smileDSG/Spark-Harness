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



# ---------------- ModelSummaryGenerator（Phase 98） ----------------

from context_summary import _clean_history  # noqa: E402
from summary_generator import ModelSummaryGenerator  # noqa: E402


def _long_history():
    return [
        {"message_id": i, "role": "user" if i % 2 else "assistant",
         "content": f"第{i}条：约定使用 {i} 号方案"}
        for i in range(1, 9)
    ]


def _fake_chat(text="模型写的摘要：约定使用 1 号方案。"):
    calls = []

    def chat_fn(messages):
        calls.append(list(messages))
        return {"text": text, "tokens": 30}

    return chat_fn, calls


def test_model_generator_short_history_needs_no_summary():
    chat_fn, calls = _fake_chat()
    gen = ModelSummaryGenerator(RollingSummaryBuilder(recent_messages=8), chat_fn=chat_fn)
    assert gen.generate(_long_history()) is None
    assert calls == []  # 不需要摘要时绝不发起模型调用


def test_model_generator_rewrites_text_only_keeps_bookkeeping():
    chat_fn, calls = _fake_chat()
    gen = ModelSummaryGenerator(
        RollingSummaryBuilder(recent_messages=2, max_summary_tokens=80), chat_fn=chat_fn)
    result = gen.generate(_long_history())
    assert result is not None and result.source == "model"
    assert "模型写的摘要" in result.text
    assert result.version >= 1 and result.covered_message_id >= 1  # 簿记来自确定性路径
    assert len(calls) == 1 and "旧对话" in calls[0][0]["content"]


def test_model_generator_on_usage_reports_tokens():
    seen = []
    chat_fn, _ = _fake_chat()
    gen = ModelSummaryGenerator(
        RollingSummaryBuilder(recent_messages=2, max_summary_tokens=80),
        chat_fn=chat_fn, on_usage=seen.append)
    gen.generate(_long_history())
    assert seen == [30]


def test_model_generator_falls_back_when_model_raises():
    def broken(messages):
        raise ConnectionError("模型挂了")

    gen = ModelSummaryGenerator(
        RollingSummaryBuilder(recent_messages=2, max_summary_tokens=80), chat_fn=broken)
    result = gen.generate(_long_history())
    assert result is not None and result.source == "deterministic"
    assert "约定使用" in result.text  # 确定性摘要兜底


def test_model_generator_falls_back_when_model_returns_empty():
    chat_fn, _ = _fake_chat(text="")
    gen = ModelSummaryGenerator(
        RollingSummaryBuilder(recent_messages=2, max_summary_tokens=80), chat_fn=chat_fn)
    result = gen.generate(_long_history())
    assert result is not None and result.source == "deterministic"


def test_model_generator_clips_overlong_model_text():
    chat_fn, _ = _fake_chat(text="长" * 500)
    gen = ModelSummaryGenerator(
        RollingSummaryBuilder(recent_messages=2, max_summary_tokens=40), chat_fn=chat_fn)
    result = gen.generate(_long_history())
    assert result.source == "model"
    from prompt_context import estimate_tokens
    assert estimate_tokens(result.text) <= 40  # 超长输出被裁剪，质量门不会被 token 上限卡死


def test_model_generator_incremental_merge_uses_cursor():
    chat_fn, calls = _fake_chat()
    builder = RollingSummaryBuilder(recent_messages=2, max_summary_tokens=80)
    gen = ModelSummaryGenerator(builder, chat_fn=chat_fn)
    first = gen.generate(_long_history())
    assert first is not None
    # 第二轮：构造更多历史，增量消息只含游标之后的
    extended = _long_history() + [
        {"message_id": 9, "role": "user", "content": "新增约定：目录改为 notes2"},
        {"message_id": 10, "role": "assistant", "content": "已确认"},
        {"message_id": 11, "role": "user", "content": "新增约定：预算改为 4000"},
        {"message_id": 12, "role": "assistant", "content": "已确认"},
    ]
    calls.clear()
    second = gen.generate(extended, previous=first)
    assert second is not None and second.source == "model"
    assert second.covered_message_id >= first.covered_message_id  # 游标单调
    prompt = calls[0][0]["content"]
    assert "notes2" in prompt and "第1条" not in prompt  # 只送增量，不重送旧文


def test_pending_messages_matches_build_scope():
    builder = RollingSummaryBuilder(recent_messages=2)
    pending = builder.pending_messages(_long_history())
    clean = _clean_history(_long_history())
    assert pending == clean[:-2]
    assert builder.pending_messages(_history()[:2]) == []  # 未超过 recent_messages：不需要摘要
