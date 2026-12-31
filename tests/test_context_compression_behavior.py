"""端到端"真的会自动压缩"的行为回归（零模型、零 Credits）。

单测锁的是函数契约；这里锁的是运行期可观察行为：上下文涨起来时，
prepare_messages 会自动压旧工具结果、滚动摘要会自动生成并逐轮推进、
KV 前缀指纹会随稳定前缀保持不变（改一个字就被捕获）。全走小 3k 档位逼出压缩。

跑法：python -m pytest -q test_context_compression_behavior.py
"""

from budget import BudgetLedger
from context_policy import ContextPolicy
from prompt_context import (
    PromptContextBuilder, stable_prefix_fingerprint_from_messages,
)

BIG = "这是一段很长的文件正文，逐字都要保住关键数字 42。" * 40


def _tool_chain(n_turns, system="你是笔记助手。以工具结果为准。"):
    chain = [{"role": "system", "content": system},
             {"role": "user", "content": "把目录里每个文件都读一遍并总结"}]
    for t in range(1, n_turns + 1):
        cid = f"c{t}"
        chain.append({"role": "assistant", "content": "",
                      "tool_calls": [{"id": cid, "type": "function",
                                      "function": {"name": "read_file",
                                                   "arguments": f'{{"path":"f{t}.md"}}'}}]})
        chain.append({"role": "tool", "tool_call_id": cid, "content": f"{BIG}（第{t}个文件）"})
    return chain


def test_tool_results_compress_when_over_budget():
    """旧工具结果超预算 → 触发 compress_oldest，且被压的确实变短、整体不越硬上限。"""
    builder = PromptContextBuilder(policy=ContextPolicy.from_profile("3k"))
    chain = _tool_chain(6)
    ledger = BudgetLedger(token_budget=builder.policy.effective_limit)
    prepared, pack = builder.prepare_messages(
        chain, ledger=ledger, stage="react", tool_result_budget=400,
    )
    assert "tool_result:compress_oldest" in pack.compression_actions
    tool_contents = [str(m.get("content") or "") for m in prepared if m.get("role") == "tool"]
    assert len(tool_contents) >= 2
    assert len(tool_contents[0]) < len(BIG) * 0.9, "最早的工具结果应已被压缩"
    assert pack.total_estimated_tokens <= builder.policy.effective_limit


def test_stable_prefix_fingerprint_tracks_system_change():
    """前缀指纹语义：开头连续 system 不变则稳定；改一个字就变（缓存失效可观测）。"""
    a = stable_prefix_fingerprint_from_messages(_tool_chain(2))
    b = stable_prefix_fingerprint_from_messages(_tool_chain(2))
    assert a == b
    changed = _tool_chain(2, system="你是笔记助手。以工具结果为准。改一个字")
    assert stable_prefix_fingerprint_from_messages(changed) != a


def test_rolling_summary_auto_fires_and_advances(monkeypatch):
    """逐轮增长的历史会自动生成滚动摘要、版本单调推进、旧轮内容折叠进摘要段。"""
    import agent_loop as al
    import config

    monkeypatch.setattr(config, "CONTEXT_POLICY_PROFILE", "3k", raising=False)
    monkeypatch.setattr(config, "HISTORY_REPLAY_ROUNDS", 3, raising=False)

    state = al.AgentState(goal="把这份长报告整理成三条结论并写到 报告.md", mode="react")
    assert state.summary_generator is None  # 走确定性摘要器，绝不调模型

    history, versions, prompt_ceiling = [], [], []
    long_u = "帮我看看这份报告：" + "第一章啰嗦地讲了背景。" * 15
    long_a = "读完了，主要讲背景。" + "有几个指标要核对。" * 15
    policy = al._context_policy()
    for turn in range(1, 9):
        history.append({"role": "user", "content": f"（第{turn}轮）{long_u}", "message_id": 2 * turn - 1})
        history.append({"role": "assistant", "content": f"（第{turn}轮答复）{long_a}", "message_id": 2 * turn})
        ledger = BudgetLedger(token_budget=policy.effective_limit)
        al._build_prompt_messages(state, ledger, history=list(history))
        estimate = ledger.snapshot()["context_estimates"][-1]
        prompt_ceiling.append(estimate["total"])
        if state.history_summary:
            versions.append(state.history_summary["version"])

    # 1) 摘要确实自动生成了
    assert state.history_summary is not None, "长历史应自动触发滚动摘要"
    assert state.history_summary["version"] >= 1
    # 2) 版本随轮次单调不减地推进（每有新淘汰消息就 +1）
    assert versions == sorted(versions) and len(set(versions)) >= 3, f"版本应逐轮推进：{versions}"
    # 3) prompt 总量随历史翻倍却基本封顶（不撑爆窗口）——压缩把增长摁住了
    assert max(prompt_ceiling) <= policy.effective_limit
    assert prompt_ceiling[-1] - prompt_ceiling[3] < 200, (
        f"历史从 8→16 条翻倍，prompt 却应保持近似封顶：{prompt_ceiling}"
    )
    # 4) 最终 prompt 里确实带上了"稳定会话摘要"段
    final = al._build_prompt_messages(state, BudgetLedger(token_budget=9999), history=list(history))
    assert any("稳定会话摘要" in str(m.get("content")) for m in final)
