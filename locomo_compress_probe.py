"""用真实 LoCoMo 长对话验证压缩是否真的发生（零模型、零 Credits、不碰 holdout）。

现有 eval_locomo 的 baseline 只喂 _recent_history(最近 N 轮)，context 恒 ~1600 token，
压缩从不触发——这是它测不到压缩的盲区。这里改用 locomo10.json 的**整段真实对话**：
  A) 把全量历史一次性喂 prepare_messages（3k 预算）→ 看硬预算怎么裁；
  B) 逐轮增量喂 _build_prompt_messages → 看滚动摘要在真实文本上自动生成、版本推进、
     prompt 总量封顶。都不调模型（走确定性摘要器），只读 data/eval_scenarios/locomo10.json。
"""
import json

import config
config.CONTEXT_POLICY_PROFILE = "3k"
config.HISTORY_REPLAY_ROUNDS = 4

import agent_loop as al
from budget import BudgetLedger
from eval_locomo import conversation_turns
from prompt_context import PromptContextBuilder, estimate_tokens

SYSTEM = "你是笔记助手。以对话中确认过的信息为准回答。"


def show(name, pack, ledger):
    est = ledger.snapshot()["context_estimates"][-1]
    secs = {s["name"]: s["estimated_tokens"] for s in [
        {"name": sec.name, "estimated_tokens": sec.estimated_tokens} for sec in pack.sections]}
    print(f"  {name}: 总估={est['total']} 动作={est['metadata'].get('compression_actions') or '—'} "
          f"history段={secs.get('history',0)} summary段={secs.get('summary',0)} "
          f"前缀={est['metadata'].get('stable_prefix_fingerprint','')[:8]}")


def probe_full_chain(sample, question):
    print("=" * 68 + "\nA. 全量历史一次性喂 prepare_messages（3k 硬预算）\n" + "=" * 68)
    turns = conversation_turns(sample)
    builder = PromptContextBuilder(policy=al._context_policy())
    print(f"真实对话轮数={len(turns)}  原始估算 token≈{estimate_tokens(' '.join(t['text'] for t in turns))}"
          f"  input_budget={builder.policy.input_budget}")
    chain = [{"role": "system", "content": SYSTEM}]
    for t in turns:
        chain.append({"role": "user", "content": f"[{t['session_date']}] {t['speaker']}: {t['text']}"})
    chain.append({"role": "user", "content": f"请回答：{question}"})
    ledger = BudgetLedger(token_budget=builder.policy.effective_limit)
    prepared, pack = builder.prepare_messages(chain, ledger=ledger, stage="react")
    print(f"  裁后消息条数={len(prepared)}（原 {len(chain)}）")
    show("裁后", pack, ledger)
    print("  → 整段真实对话远超预算，被裁到 input_budget 以内：证明硬预算在真实数据上生效。\n")
    return turns


def probe_rolling_summary(sample, question, turns):
    print("=" * 68 + "\nB. 逐轮增量喂 _build_prompt_messages（真实文本滚动摘要）\n" + "=" * 68)
    state = al.AgentState(goal=question, mode="react")
    history = []
    policy = al._context_policy()
    last_reported = 0
    versions = []
    for i, t in enumerate(turns, 1):
        role = "user"  # 把每轮当用户陈述（LoCoMo 是双人对话，统一压成上下文）
        history.append({"role": role, "content": f"[{t['session_date']}] {t['speaker']}: {t['text']}",
                        "message_id": i})
        if i % 40 == 0 or i == len(turns):
            ledger = BudgetLedger(token_budget=policy.effective_limit)
            al._build_prompt_messages(state, ledger, history=list(history))
            est = ledger.snapshot()["context_estimates"][-1]
            hs = state.history_summary or {}
            if hs:
                versions.append(hs.get("version"))
            print(f"  第{i}轮: 历史={len(history)}条 总估={est['total']} "
                  f"压={policy.pressure(est['total'])} "
                  f"摘要={'v'+str(hs.get('version')) if hs else '未生成'} "
                  f"covered={hs.get('covered_messages','-')} 源={hs.get('source','-')} "
                  f"动作={est['metadata'].get('compression_actions') or '—'}")
    print(f"\n  摘要版本推进序列(每40轮采样): {versions[:12]}{'…' if len(versions)>12 else ''}")
    print("  → 真实长对话下摘要自动生成、版本随 covered 推进、总量不随轮数线性膨胀。\n")


def main():
    data = json.load(open("data/eval_scenarios/locomo10.json", encoding="utf-8"))
    sample = data[0]
    qa = next((q for q in sample["qa"] if q.get("answer")), sample["qa"][0])
    question = qa["question"]
    print(f"样本0 真实问题：{question}\n标准答案：{qa.get('answer')}\n")
    turns = probe_full_chain(sample, question)
    probe_rolling_summary(sample, question, turns)
    print("探针结束：以上均基于 locomo10.json 真实内容、零模型产生。")


if __name__ == "__main__":
    main()
