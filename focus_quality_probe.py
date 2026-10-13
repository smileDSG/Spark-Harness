"""② 任务感知 focus 的真实模型质量对比（本地 ollama qwen3:4b，零 Credits）。

同一个"长历史"分别用 focus=目标 与 focus=空 走真实 ModelSummaryGenerator，
看摘要是否更保住与目标相关的关键事实/数字/文件名/日期，并把无关闲聊压掉。
历史里刻意把关键信息放在"会被摘要的旧轮"，把噪音放在可丢弃处。
"""
from context_summary import RollingSummaryBuilder
from summary_generator import ModelSummaryGenerator

import requests

OLLAMA_URL = "http://127.0.0.1:11434/v1"
MODEL = "qwen3:4b"

GOAL = "把销售数据核对清楚，找出 Q1 华东区退款率异常的原因，并把结论写到 报告.md"

# recent_messages=3 → 前 5 条是"被淘汰、要进摘要"的旧轮；最后 3 条保留原样。
HISTORY = [
    {"role": "user", "content": "我要核对华东区退款率。记得 2026-03-05 那次活动后退款暴增，具体数字是退款率 42%。"},
    {"role": "assistant", "content": "收到：华东区 2026-03-05 活动后退款率 42%，这是关键异常点。"},
    {"role": "user", "content": "根因查到是 SKU A-7788 的物流破损，赔付口径写进了 退款台账.xlsx 第 3 页。"},
    {"role": "assistant", "content": "明白：SKU A-7788 物流破损，赔付口径见 退款台账.xlsx 第3页。预算上限 8000 元别超。"},
    {"role": "user", "content": "对了今天下午有雨，记得收衣服，还有晚上约了吃饭。"},  # 噪音，与目标无关
    {"role": "assistant", "content": "好的，那我把华东区 Q1 退款率异常的结论整理好，写到 报告.md。"},
    {"role": "user", "content": "结论先给我一版草稿。"},
    {"role": "assistant", "content": "草稿：华东区 Q1 退款率异常主因是 SKU A-7788 物流破损。"},
]

KEY_TOKENS = ["42", "2026-03-05", "A-7788", "退款台账", "8000", "报告.md", "华东"]
NOISE_TOKENS = ["收衣服", "吃饭", "有雨"]


def chat_fn(messages):
    """直连 ollama：关掉 qwen3 思考模式，否则 content 为空会触发确定性回退、focus 白测。"""
    resp = requests.post(
        OLLAMA_URL + "/chat/completions",
        json={"model": MODEL, "messages": messages, "stream": False,
              "think": False, "temperature": 0,
              "options": {"num_ctx": 4096, "temperature": 0}},
        timeout=120,
    )
    resp.raise_for_status()
    data = resp.json()
    text = (data["choices"][0]["message"].get("content") or "").strip()
    usage = data.get("usage") or {}
    return {"text": text, "tokens": usage.get("total_tokens")}


def run(focus):
    gen = ModelSummaryGenerator(
        RollingSummaryBuilder(recent_messages=3, trigger_tokens=200, max_summary_tokens=160),
        chat_fn=chat_fn,
    )
    out = gen.generate(HISTORY, previous=None, focus=focus)
    text = out.text if out is not None else ""
    hit = [t for t in KEY_TOKENS if t in text]
    noise = [t for t in NOISE_TOKENS if t in text]
    return text, hit, noise


def main():
    print(f"模型：{MODEL} @ {OLLAMA_URL}\n目标：{GOAL}\n")

    print("=" * 30 + " A. 不带 focus（现行默认） " + "=" * 30)
    a_text, a_hit, a_noise = run("")
    print(a_text)
    print(f"\n保留关键信息 {len(a_hit)}/{len(KEY_TOKENS)}: {a_hit}")
    print(f"混入噪音 {len(a_noise)}/{len(NOISE_TOKENS)}: {a_noise}")

    print("\n" + "=" * 30 + " B. 带 focus（任务感知 ②） " + "=" * 30)
    b_text, b_hit, b_noise = run(GOAL)
    print(b_text)
    print(f"\n保留关键信息 {len(b_hit)}/{len(KEY_TOKENS)}: {b_hit}")
    print(f"混入噪音 {len(b_noise)}/{len(NOISE_TOKENS)}: {b_noise}")

    print("\n" + "=" * 20 + " 结论 " + "=" * 20)
    print(f"关键信息保留：A {len(a_hit)} → B {len(b_hit)}（越高越好）")
    print(f"噪音混入：A {len(a_noise)} → B {len(b_noise)}（越低越好）")


if __name__ == "__main__":
    main()
