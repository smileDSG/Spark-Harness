"""组件⑤ 的排队闸门 + 全局兜底测试（进程内跑的，方便故意造异常）。

运行：python test_gate.py
"""

import threading

from fastapi.testclient import TestClient

import agent_loop
import config
import errors
import main


def line(title):
    print("\n" + "#" * 56)
    print("#", title)
    print("#" * 56)


client = TestClient(main.app, raise_server_exceptions=False)


# ---------- 1. 正常请求 ----------
line("1. 正常请求（闸门空闲时）")
resp = client.post("/agent", json={"text": "笔记目录里有哪些文件？"})
print("状态码：", resp.status_code)
print("回答：", resp.json().get("answer", "")[:80])


# ---------- 2. 闸门被占住 → 应返回 429 ----------
line("2. 闸门被占住（模拟另一个请求正在推理）")
origin_wait = config.QUEUE_WAIT_SECONDS
config.QUEUE_WAIT_SECONDS = 0            # 不等了，立刻给结论
main._gpu_gate.acquire()                 # 假装有人正在占用显卡
try:
    resp = client.post("/agent", json={"text": "你好"})
    print("状态码：", resp.status_code, "（429 = 正在忙，请你稍后重试）")
    print("提示：", resp.json().get("detail"))
finally:
    main._gpu_gate.release()
    config.QUEUE_WAIT_SECONDS = origin_wait


# ---------- 3. 闸门释放后又能正常服务 ----------
line("3. 闸门释放后，服务恢复正常")
resp = client.post("/agent", json={"text": "读书笔记.md 的第一条收获是什么？"})
print("状态码：", resp.status_code)
print("回答：", resp.json().get("answer", "")[:100])


# ---------- 4. 全局兜底：故意让内部炸一个异常 ----------
line("4. 全局兜底（把 agent_loop.run 换成会爆炸的函数）")
origin_run = agent_loop.run


def boom(*args, **kwargs):
    raise RuntimeError("故意炸一个，看看兜底接不接得住")


agent_loop.run = boom
try:
    resp = client.post("/agent", json={"text": "你好"})
    print("状态码：", resp.status_code, "（500 = 服务内部出错）")
    print("返回给用户的内容：", resp.json().get("detail"))
    print("（注意：没有把 Python 堆栈甩给用户，堆栈只打在服务端日志里）")
finally:
    agent_loop.run = origin_run


# ---------- 5. 并发压一下：两个请求同时打 ----------
line("5. 两个请求同时打进来（应该被闸门串行化，不会把显卡干爆）")
results = []


def hit(text):
    r = client.post("/agent", json={"text": text})
    results.append((text, r.status_code, r.json().get("answer", "")[:40] if r.status_code == 200 else r.json()))


threads = [
    threading.Thread(target=hit, args=("念一下计划.md 的目标是什么",)),
    threading.Thread(target=hit, args=("念一下今日结论.md 写了什么",)),
]
for t in threads:
    t.start()
for t in threads:
    t.join()

for text, code, answer in results:
    print(f"  「{text[:14]}…」→ {code}  {answer}")

print("\n说明：两个请求都拿到 200，说明闸门把它们排队处理了；没有 429 说明等待没超时。")

line("测试结束")
