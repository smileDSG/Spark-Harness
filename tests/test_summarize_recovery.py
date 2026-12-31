"""_summarize 收口兜底链的定向回归（2026-10-04 审计 P0 修复）。

背景：budget 停止或步骤被标 blocked（有产出但验收未逐字满足）时，旧版 _summarize
只认 done/failed 步骤，info_lines 为空就返回固定兜底文案，把已流式产出的正确答案
丢掉——9-29 实机 90 条失败里 43 条由此造成。本文件锁定修复行为：

  1. blocked 步骤的结果必须进入汇总素材；
  2. info_lines 为空时回落到 fallback_text / state.last_result，而不是固定文案；
  3. 真的什么都没有时，才返回固定文案（诚实收口，不伪造内容）。

跑法：python -m pytest -q test_summarize_recovery.py（不需要模型服务）
"""

import agent_loop
from agent_loop import AgentState, Step, _summarize
from budget import BudgetLedger

RESULT_TEXT = "recovered: retry path is healthy"


def _state(steps):
    return AgentState(goal="测试目标", mode="plan", plan=steps)


def _offline_chat(monkeypatch):
    def fake_chat(messages, **kwargs):
        raise agent_loop.model_client.ModelError("测试环境：模型不可用")
    monkeypatch.setattr(agent_loop.model_client, "chat", fake_chat)


def test_blocked_step_result_enters_summary(monkeypatch):
    """blocked 步骤有产出时，内容必须进入汇总，不能被兜底文案替换。"""
    _offline_chat(monkeypatch)
    state = _state([Step(id=1, goal="读 recovery.md 并报告", status="blocked",
                         result=RESULT_TEXT)])
    answer = _summarize(state, BudgetLedger(), [], verbose=False)
    assert "recovered" in answer


def test_empty_info_falls_back_to_execution_text():
    """info_lines 为空但执行器已有产出时，回落到 fallback_text。"""
    state = _state([Step(id=1, goal="还没跑的一步", status="pending")])
    answer = _summarize(state, BudgetLedger(), [], fallback_text=RESULT_TEXT)
    assert answer == RESULT_TEXT


def test_empty_info_falls_back_to_last_result():
    """没有 fallback_text 时，回落到 state.last_result（direct/react 路径的产出）。"""
    state = _state([Step(id=1, goal="还没跑的一步", status="pending")])
    state.last_result = "上一轮执行产出"
    answer = _summarize(state, BudgetLedger(), [])
    assert answer == "上一轮执行产出"


def test_truly_nothing_keeps_honest_fallback():
    """确实什么都没有时，保留固定文案如实收口，不伪造内容。"""
    state = _state([Step(id=1, goal="还没跑的一步", status="pending")])
    answer = _summarize(state, BudgetLedger(), [])
    assert "没能回答" in answer


def test_done_steps_still_prefer_summary_model(monkeypatch):
    """正常路径行为不变：有 done 步骤时仍走汇总模型，不使用 fallback_text。"""
    def fake_chat(messages, **kwargs):
        return {"text": "汇总完成", "tokens": 10}
    monkeypatch.setattr(agent_loop.model_client, "chat", fake_chat)
    state = _state([Step(id=1, goal="查内容", status="done", result="事实A")])
    answer = _summarize(state, BudgetLedger(), [], fallback_text="执行器文本")
    assert "汇总完成" in answer


def test_run_passes_execution_text_via_fallback_chain():
    """run() 收口把最后一轮 EXECUTE 产出接进兜底链——用源码级检查锁定接线，
    避免未来重构时悄悄断开。"""
    import inspect
    src = inspect.getsource(agent_loop)
    assert "fallback_text=last_execution_text" in src
    assert 'last_execution_text = execution_out["text"]' in src
