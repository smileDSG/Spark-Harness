"""LoCoMo 召回 A/B：压缩 vs 不压(大窗口) vs 检索 —— 本地 qwen3:4b，零 Credits，dev only，不碰 holdout。

对样本前几道有答案的问题，把三种上下文各喂模型作答，用 eval_locomo.score_answer 打分：
  ① 大窗口原文(no-compress)：最近 N 轮原样塞进窗口（不摘要不裁），作为高上下文天花板参照；
  ② 3k 压缩(compress)：真实生产压缩器 prepare_messages 的输出（drop_oldest/封顶）；
  ③ 检索(retrieval)：BM25 按问题 rank 出的 top-k 轮次（memory 检索路径）。
比较三者召回，验证 §2.7.6：压缩保证上下文卫生，精确事实靠检索。
"""
import json

import config
config.CONTEXT_POLICY_PROFILE = "3k"
config.HISTORY_REPLAY_ROUNDS = 4

import requests
from budget import BudgetLedger
from eval_locomo import conversation_turns, score_answer
from locomo_ranker import bm25_index, rank
from prompt_context import PromptContextBuilder

OLLAMA_URL = "http://127.0.0.1:11434/v1"
MODEL = "qwen3:4b"
NUM_CTX = 8192
N_QUESTIONS = 4
SYSTEM = ("Answer the question using ONLY the conversation below. "
          "Reply in English, briefly (a few words). If unsure, say 'unknown'.")


def ask(context: str, question: str) -> str:
    resp = requests.post(
        OLLAMA_URL + "/chat/completions",
        json={"model": MODEL, "stream": False, "think": False, "temperature": 0,
              "options": {"num_ctx": NUM_CTX, "temperature": 0},
              "messages": [
                  {"role": "system", "content": SYSTEM},
                  {"role": "user", "content": f"Conversation:\n{context}\n\nQuestion: {question}\nAnswer in English, briefly:"},
              ]},
        timeout=300,
    )
    resp.raise_for_status()
    return (resp.json()["choices"][0]["message"].get("content") or "").strip()


def fmt(turn):
    return f"[{turn['session_date']}] {turn['speaker']}: {turn['text']}"


def big_window(turns):  # ① 不压：最近窗口原样
    return "\n".join(fmt(t) for t in turns[-40:])


def compressed(turns, question):  # ② 真压缩器输出
    builder = PromptContextBuilder(policy=__import__("agent_loop")._context_policy())
    chain = [{"role": "user", "content": fmt(t)} for t in turns] + [
        {"role": "user", "content": f"问题：{question}"}]
    prepared, _pack = builder.prepare_messages(chain, ledger=BudgetLedger(token_budget=3000), stage="react")
    return "\n".join(str(m.get("content") or "") for m in prepared if m.get("role") == "user"), _pack


def retrieval(turns, question, index):  # ③ BM25 top-k
    ids = rank(question, turns, index, variant="v2", limit=8)
    by_id = {t["dia_id"]: t for t in turns}
    return "\n".join(fmt(by_id[i]) for i in ids if i in by_id)


def main():
    data = json.load(open("data/eval_scenarios/locomo10.json", encoding="utf-8"))
    sample = data[0]
    turns = conversation_turns(sample)
    index = bm25_index(turns)
    by_id = {t["dia_id"]: t for t in turns}

    qs = [q for q in sample["qa"] if q.get("answer") and q.get("evidence")][:N_QUESTIONS]
    agg = {c: [] for c in ("no-compress", "compress", "retrieval")}

    print("预热模型（首次加载到显存较慢）…", ask("A: 你好", "对方说了什么？")[:20], "\n", flush=True)
    print(f"模型 {MODEL}  num_ctx={NUM_CTX}  问题数={len(qs)}  对话轮数={len(turns)}\n", flush=True)
    for q in qs:
        question, gold = q["question"], q["answer"]
        ev = q.get("evidence", [])
        c_big = ask(big_window(turns), question)
        c_cmp, pack = compressed(turns, question)
        c_cmp_ans = ask(c_cmp, question)
        c_ret_ans = ask(retrieval(turns, question, index), question)

        s_big = score_answer(c_big, gold)
        s_cmp = score_answer(c_cmp_ans, gold)
        s_ret = score_answer(c_ret_ans, gold)
        agg["no-compress"].append(s_big["token_f1"])
        agg["compress"].append(s_cmp["token_f1"])
        agg["retrieval"].append(s_ret["token_f1"])

        print(f"Q: {question}")
        print(f"  金标: {gold}   证据dia: {ev}")
        print(f"  ① 不压(大窗口) → {c_big[:70]!r}  f1={s_big['token_f1']:.2f} em={s_big['exact_match']}")
        print(f"  ② 3k压缩       → {c_cmp_ans[:70]!r}  f1={s_cmp['token_f1']:.2f} em={s_cmp['exact_match']}  (压缩后context≈{len(c_cmp)}字)")
        print(f"  ③ BM25检索     → {c_ret_ans[:70]!r}  f1={s_ret['token_f1']:.2f} em={s_ret['exact_match']}")
        print()

    n = max(1, len(qs))
    print("=" * 40 + " 汇总（平均 token_f1） " + "=" * 40)
    print(f"① 不压(大窗口) 平均 f1 = {sum(agg['no-compress'])/n:.3f}")
    print(f"② 3k 压缩      平均 f1 = {sum(agg['compress'])/n:.3f}")
    print(f"③ BM25 检索    平均 f1 = {sum(agg['retrieval'])/n:.3f}")


if __name__ == "__main__":
    main()
