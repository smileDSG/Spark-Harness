"""探针脚本：验证本地模型能不能正确输出"工具调用"。

跑法：python probe_tools.py
看回来的 JSON 里 message.tool_calls 有没有内容。
"""

import json

import requests

import config
import tools

question = "帮我看看笔记目录里都有哪些文件"

body = {
    "model": config.MODEL_NAME,
    "messages": [
        {
            "role": "system",
            "content": (
                "你是一个笔记管家。当用户的问题需要查看文件时，请调用相应的工具，"
                "不要凭空猜测文件内容。"
            ),
        },
        {"role": "user", "content": question},
    ],
    "tools": tools.get_tool_specs(),
    "temperature": 1.0,
    "top_p": 0.95,
    "max_tokens": 512,
    "chat_template_kwargs": {"enable_thinking": False},
}

print("问题：", question)
print("带了", len(body["tools"]), "个工具：", [t["function"]["name"] for t in body["tools"]])
print("-" * 50)

resp = requests.post(config.MODEL_URL + "/chat/completions", json=body, timeout=120)
print("HTTP 状态码：", resp.status_code)

data = resp.json()
message = (data.get("choices") or [{}])[0].get("message") or {}

print("\n【模型返回的完整消息】")
print(json.dumps(message, ensure_ascii=False, indent=2)[:1500])

print("\n【判定】")
if message.get("tool_calls"):
    print("✅ 支持工具调用！模型要求调用：")
    for call in message["tool_calls"]:
        print("   ", json.dumps(call, ensure_ascii=False))
else:
    print("❌ 没有返回 tool_calls，模型把调用写成了正文：")
    print("   ", repr((message.get("content") or "")[:300]))
